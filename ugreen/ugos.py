"""
Sign-in with a NAS user: asks UGOS whether name and password are correct.

UGREEN documents no login API for apps outside UGOS. This follows what the
UGOS web interface itself does (seen in UGOS Pro 1.22):

    POST v1/verify/check       answers with an RSA key in x-rsa-token
    POST v1/verify/login       name + password encrypted with that key
    POST v1/verify/code/login  the 2FA code, if the account has 2FA
    PUT  v1/verify/logout      ends the UGOS session again

Only the answer counts: the UGOS session is closed right away, and neither the
password nor UGOS's token is stored. An UGOS update can break this, so
everything unexpected is a refusal, never a sign-in.
"""
import base64
import hashlib
import http.client
import json
import logging
import re
import secrets
import ssl
import urllib.error
import urllib.parse
import urllib.request

LOGGER = logging.getLogger("ugos")

WRONG_PASSWORD = 1003
DISABLED = (1000, 1001)


class Refused(Exception):
    """No sign-in. `key` names the text the login page shows."""

    def __init__(self, key):
        super().__init__(key)
        self.key = key


class CodeNeeded(Exception):
    """Name and password are correct, the account's 2FA code is missing."""

    def __init__(self, token_id):
        super().__init__("2FA code needed")
        self.token_id = token_id


# --- RSA (PKCS#1 v1.5), as the standard library has none --------------------

def _der(data, pos, tag):
    """(start, end) of the DER element at `pos`, which must have this tag."""
    if data[pos] != tag:
        raise ValueError("unexpected DER tag")
    length, pos = data[pos + 1], pos + 2
    if length & 0x80:
        count = length & 0x7F
        length, pos = int.from_bytes(data[pos:pos + count], "big"), pos + count
    if pos + length > len(data):
        raise ValueError("DER element too long")
    return pos, pos + length


def parse_public_key(pem):
    """(modulus, exponent). UGOS labels the key "RSA PUBLIC KEY" although it is
    a SubjectPublicKeyInfo; both forms are read, whatever the label says."""
    der = base64.b64decode(re.sub(r"-----[^-]+-----|\s", "", pem))
    pos, _ = _der(der, 0, 0x30)
    if der[pos] == 0x30:  # SubjectPublicKeyInfo: algorithm, then the key as bit string
        _, pos = _der(der, pos, 0x30)
        pos, _ = _der(der, pos, 0x03)
        pos, _ = _der(der, pos + 1, 0x30)
    start, end = _der(der, pos, 0x02)
    modulus = int.from_bytes(der[start:end], "big")
    start, end = _der(der, end, 0x02)
    if modulus.bit_length() < 1024:
        raise ValueError("RSA key too short")
    return modulus, int.from_bytes(der[start:end], "big")


def encrypt(pem, text):
    modulus, exponent = parse_public_key(pem)
    size, message = (modulus.bit_length() + 7) // 8, text.encode("utf-8")
    if len(message) > size - 11:
        raise Refused("wrong_nas_login")
    padding = bytes(secrets.randbelow(255) + 1 for _ in range(size - 3 - len(message)))
    block = b"\0\2" + padding + b"\0" + message
    return base64.b64encode(pow(int.from_bytes(block, "big"), exponent, modulus).to_bytes(size, "big")).decode()


# --- requests -----------------------------------------------------------------

class Client:
    def __init__(self, url, client_id):
        self.base = url.rstrip("/") + "/ugreen/v1/verify/"
        self.headers = {"Content-Type": "application/json", "UG-Client-Id": client_id}
        # UGOS uses its own certificate. The connection stays inside the NAS,
        # and the password is encrypted once more with UGOS's key.
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=context))

    def _call(self, method, path, body=None, headers=None):
        """Returns (code, data, response headers)."""
        request = urllib.request.Request(
            self.base + path, method=method, headers=dict(self.headers, **(headers or {})),
            data=None if body is None else json.dumps(body).encode("utf-8"))
        name = path.split("?")[0]  # for the log: the query can hold a token
        try:
            try:
                response = self.opener.open(request, timeout=15)
            except urllib.error.HTTPError as e:
                response = e  # UGOS may put its code into an error page's body
            with response:
                answer = json.loads(response.read(1024 * 1024))
                answer_headers = response.headers
            code, data = int(answer["code"]), answer.get("data")
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException) as e:
            if isinstance(e, http.client.HTTPException):
                e = type(e).__name__  # its text quotes what UGOS sent
            LOGGER.error("UGOS did not answer %s as expected: %r", name, e)
            raise Refused("ugos_unreachable") from None
        if code != 200:
            LOGGER.warning("UGOS refused %s: code %s, %s", name, code, str(answer.get("msg"))[:200])
        return code, data if isinstance(data, dict) else {}, answer_headers

    def login(self, username, password):
        """Returns {"username", "admin"}; raises CodeNeeded or Refused."""
        _, _, headers = self._call("POST", "check", {"username": username})
        try:
            key = base64.b64decode(headers.get("x-rsa-token") or "").decode("ascii")
            secret = encrypt(key, password)
        except (ValueError, IndexError):
            LOGGER.error("UGOS sent no usable RSA key")
            raise Refused("ugos_unreachable") from None
        code, data, _ = self._call("POST", "login", {
            "username": username, "password": secret, "keepalive": False, "otp": True,
            "is_simple": False, "support_force_otp": True})
        self._check(code, "wrong_nas_login")
        # These answers also have code 200, but nobody is signed in yet
        if data.get("enable_force_otp"):
            raise Refused("ugos_needs_setup")
        if data.get("enable_otp"):
            token_id = data.get("token_id") or data.get("token")
            if not token_id:
                raise Refused("ugos_unreachable")
            raise CodeNeeded(token_id)
        return self._signed_in(data)

    def verify_code(self, token_id, code):
        """Second step after CodeNeeded, with the code of the authenticator app."""
        status, data, _ = self._call("POST", "code/login", {
            "code": code, "type": 1, "token_id": token_id, "trust": False,
            "trust_info": {"client_type": "web", "system": "Linux", "dev_name": "iCloud Sync"}})
        self._check(status, "wrong_otp")
        return self._signed_in(data)

    @staticmethod
    def _check(code, refusal):
        if code in DISABLED:
            raise Refused("account_disabled")
        if code != 200:
            raise Refused(refusal if code == WRONG_PASSWORD or refusal == "wrong_otp" else "ugos_refused")

    def _signed_in(self, data):
        token, username = data.get("token"), data.get("username")
        if not (isinstance(token, str) and token and isinstance(username, str) and username):
            LOGGER.error("UGOS's answer has no token or user name; fields: %s", ", ".join(sorted(data)))
            raise Refused("ugos_unreachable")
        self._logout(token)
        if data.get("enable_change_pwd") or data.get("password_expire"):
            raise Refused("ugos_needs_setup")
        return {"username": username, "admin": data.get("role") == "admin"}

    def _logout(self, token):
        try:
            self._call("PUT", "logout?" + urllib.parse.urlencode({"token": token}), headers={
                "X-Ugreen-Security-Key": hashlib.md5(token.encode()).hexdigest()})
        except Refused:
            pass  # logged; the session ends by itself
