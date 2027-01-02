"""
Tests of the question to File Station whether a user may write to a folder.

Run with: python3.8 -m unittest discover -s tests -v
"""

import os, types, unittest
from unittest import mock

import photo_account  # sets the paths
import requests
import users

REQUEST = {"HTTP_COOKIE": "id=x", "HTTP_X_SYNO_TOKEN": "t", "HTTP_HOST": "nas:5000",
           "SERVER_PORT": "5000", "HTTPS": ""}


class TargetSessionTest(unittest.TestCase):
    def ask(s, **env):
        """The answer and the headers DSM gets."""
        answer = {"success": True, "data": {"files": [{"additional": {"perm": {"acl": {"write": True}}}}]}}
        with mock.patch.dict(os.environ, dict(REQUEST, **env)), \
                mock.patch.object(requests, "post", return_value=types.SimpleNamespace(json=lambda: answer)) as post:
            return users.can_write("/volume1/photo", "user"), post.call_args[1]["headers"]

    def test_address_of_the_browser(s):
        """DSM ends a session that is used from another address."""
        for address in ("192.0.2.7", "2001:db8::7"):
            ok, headers = s.ask(REMOTE_ADDR=address)
            s.assertTrue(ok)
            s.assertEqual(headers["X-Forwarded-For"], address)

    def test_without_address(s):
        ok, headers = s.ask(REMOTE_ADDR="")
        s.assertTrue(ok)
        s.assertNotIn("X-Forwarded-For", headers)


if __name__ == "__main__":
    unittest.main()
