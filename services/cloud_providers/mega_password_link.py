"""MEGA password-protected links (mega.nz/#P!…): turn one into the normal folder / file link.

Same steps as MEGA's own web client (js/ui/export.js, `exportPassword.decryptLink`):
the link data is  algorithm(1) | type(1) | public handle(6) | salt(32) | encrypted key(16 or 32) | MAC(32).
PBKDF2-HMAC-SHA512 (100,000 rounds) over the password and salt gives 64 bytes: the first part XORs the
key, the last 32 bytes are the MAC key. The MAC (HMAC-SHA256 over everything before it) shows whether
the password is right, so a wrong password is never guessed past.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
from typing import Optional

_P_LINK_RE = re.compile(r"mega(?:\.co\.nz|\.nz|\.io)/#P!([A-Za-z0-9_\-]+)", re.IGNORECASE)
_ITERATIONS = {0: 1000, 1: 100_000, 2: 100_000}       # algorithm 0 only appears in MEGA's tests
_TYPE_FOLDER, _TYPE_FILE = 0, 1


class MegaPasswordLinkError(ValueError):
    pass


def _b64url_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def password_link_data(url: str) -> Optional[bytes]:
    """The encoded data of a #P! link, or None when the URL isn't one."""
    m = _P_LINK_RE.search(url or "")
    if not m:
        return None
    try:
        data = _b64url_decode(m.group(1))
    except (ValueError, TypeError):
        raise MegaPasswordLinkError("The MEGA password link is damaged (it couldn't be decoded).")
    if len(data) < 2 + 6 + 32 + 16 + 32:
        raise MegaPasswordLinkError("The MEGA password link is incomplete.")
    if data[0] not in _ITERATIONS:
        raise MegaPasswordLinkError(f"This MEGA password link uses an unknown method ({data[0]}).")
    if data[1] not in (_TYPE_FOLDER, _TYPE_FILE):
        raise MegaPasswordLinkError("MEGA file-request links can't be downloaded.")
    return data


def unlock(data: bytes, password: str) -> Optional[str]:
    """The real mega.nz folder/file link for this password, or None when the password is wrong."""
    algorithm, link_type = data[0], data[1]
    salt = data[8:40]
    pw = str(password or "").strip().encode("utf-8")
    if not pw:
        return None
    derived = hashlib.pbkdf2_hmac("sha512", pw, salt, _ITERATIONS[algorithm], dklen=64)
    mac_key, signed, mac = derived[-32:], data[:-32], data[-32:]
    if algorithm == 1:                                   # MEGA's old links swapped key and message
        expected = hmac.new(signed, mac_key, hashlib.sha256).digest()
    else:
        expected = hmac.new(mac_key, signed, hashlib.sha256).digest()
    if not hmac.compare_digest(expected, mac):
        return None
    key_len = 16 if link_type == _TYPE_FOLDER else 32
    encrypted_key = signed[40:40 + key_len]
    if len(encrypted_key) != key_len:
        raise MegaPasswordLinkError("The MEGA password link is incomplete.")
    key = bytes(a ^ b for a, b in zip(derived[:key_len], encrypted_key))
    handle = _b64url_encode(data[2:8])
    kind = "folder" if link_type == _TYPE_FOLDER else "file"
    return f"https://mega.nz/{kind}/{handle}#{_b64url_encode(key)}"


def make_password_link(real_url_handle: bytes, key: bytes, link_type: int, password: str, salt: bytes,
                       algorithm: int = 2) -> str:
    """Build a #P! link (the reverse of `unlock`; used by the tests)."""
    derived = hashlib.pbkdf2_hmac("sha512", password.encode("utf-8"), salt, _ITERATIONS[algorithm], dklen=64)
    enc = bytes(a ^ b for a, b in zip(derived[:len(key)], key))
    signed = bytes([algorithm, link_type]) + real_url_handle + salt + enc
    mac_key = derived[-32:]
    if algorithm == 1:
        mac = hmac.new(signed, mac_key, hashlib.sha256).digest()
    else:
        mac = hmac.new(mac_key, signed, hashlib.sha256).digest()
    return "https://mega.nz/#P!" + _b64url_encode(signed + mac)
