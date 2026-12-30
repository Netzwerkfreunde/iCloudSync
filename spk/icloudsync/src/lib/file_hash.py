"""
Compares files on the NAS with photos in iCloud by content.

Apple's checksum of an original (fileChecksum, 21 bytes in Base64) is the byte
0x01 and the SHA-1 of a fixed prefix plus the file. It can therefore be
calculated from a local file, without a download. That needs the whole file to
be read, so it is only done if a name is taken, before a photo is deleted in
iCloud and for the thorough file check.
"""
import base64
import binascii
import hashlib
import os
import stat

import path_guard

_PREFIX = b"com.apple.XattrObjectSalt\0com.apple.DataObjectSalt\0"


def wanted_digest(checksum):
    """The SHA-1 in an iCloud checksum. None if it is of another kind and
    says nothing about the bytes of the file."""
    try:
        wanted = base64.b64decode(checksum or "", validate=True)
    except (binascii.Error, ValueError):
        return None
    return wanted[1:] if len(wanted) == 21 and wanted[0] == 1 else None


def file_digest(path, on_block=lambda: None):
    """The same SHA-1 of a local file. Raises OSError if it cannot be read
    and passes on what `on_block`, called after every MB, raises."""
    digest = hashlib.sha1(_PREFIX)
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(block)
            on_block()
    return digest.digest()


def same_content(root, path, checksum, size):
    """True if the file at `path` is, byte for byte, the original with this
    iCloud checksum and size.

    False in every doubtful case (other kind of checksum, link, unreadable
    file): the photo is then treated as a different one.
    """
    wanted = wanted_digest(checksum)
    if not wanted or not size:
        return False
    try:
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode) or info.st_size != size:
            return False
        path_guard.check(root, path)
        return file_digest(path) == wanted
    except OSError:
        return False
