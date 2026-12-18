"""Proton's SRP-6a variant (as in Proton's open-source `srp` package), used to open public share links.

* password hash v3/v4: bcrypt("$2y$10$" + bcrypt-base64(salt + "proton")) → expandHash(hash + modulus)
* expandHash(x) = SHA-512(x‖0) ‖ SHA-512(x‖1) ‖ SHA-512(x‖2) ‖ SHA-512(x‖3)   (256 bytes)
* numbers are little-endian, 2048-bit (256 bytes); generator 2
* the share passphrase key password: bcrypt("$2y$10$" + bcrypt-base64(salt)) without its 29-char prefix

The modulus arrives PGP-signed; its signature isn't checked here (the HTTPS connection to Proton is
what we rely on), but its size and basic properties are.
"""

from __future__ import annotations

import base64
import hashlib
import re
import secrets
from dataclasses import dataclass
from typing import Union

from Crypto.Protocol.KDF import bcrypt as _bcrypt

BYTE_LEN = 256
_STD = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
_BCRYPT = b"./ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"


class SRPError(Exception):
    pass


def expand_hash(data: bytes) -> bytes:
    return b"".join(hashlib.sha512(data + bytes([i])).digest() for i in range(4))


def _le(b: bytes) -> int:
    return int.from_bytes(b, "little")


def _to_le(n: int, length: int = BYTE_LEN) -> bytes:
    return n.to_bytes(length, "little")


def bcrypt_b64(raw: bytes) -> bytes:
    return base64.b64encode(raw).rstrip(b"=").translate(bytes.maketrans(_STD, _BCRYPT))


def _bcrypt_y(password: Union[str, bytes], salt16: bytes) -> bytes:
    pw = password.encode("utf-8") if isinstance(password, str) else bytes(password)
    if len(salt16) != 16:
        salt16 = (salt16 + b"\x00" * 16)[:16]
    out = _bcrypt(pw, 10, salt16)                          # b"$2a$10$<22 salt><31 hash>"
    return b"$2y$" + out[4:]


def compute_key_password(password: str, salt_b64: str) -> str:
    """The passphrase that opens a share's passphrase message (Proton's computeKeyPassword)."""
    if not salt_b64:
        return password
    return _bcrypt_y(password, base64.b64decode(salt_b64)).decode("ascii")[29:]


def hash_password(password: str, salt_b64: str, modulus: bytes, version: int = 4) -> bytes:
    if version not in (3, 4):
        raise SRPError(f"unsupported SRP password version {version}")
    salt = base64.b64decode(salt_b64) + b"proton"
    return expand_hash(_bcrypt_y(password, salt[:16]) + modulus)


def parse_modulus(signed: str) -> bytes:
    """The modulus bytes from Proton's PGP-signed modulus message."""
    text = str(signed or "").replace("\r", "")
    m = re.search(r"-----BEGIN PGP SIGNED MESSAGE-----\n(?:[^\n]+\n)*\n(.*?)\n-----BEGIN PGP SIGNATURE-----", text, re.S)
    body = (m.group(1) if m else text).strip()
    try:
        modulus = base64.b64decode(body)
    except ValueError:
        raise SRPError("unreadable SRP modulus")
    if len(modulus) != BYTE_LEN:
        raise SRPError("SRP modulus has the wrong size")
    return modulus


@dataclass
class SRPProofs:
    client_ephemeral: bytes
    client_proof: bytes
    expected_server_proof: bytes

    def b64(self) -> dict:
        return {"ClientEphemeral": base64.b64encode(self.client_ephemeral).decode(),
                "ClientProof": base64.b64encode(self.client_proof).decode()}


def generate_proofs(modulus: bytes, hashed_password: bytes, server_ephemeral: bytes,
                    client_secret: int = 0) -> SRPProofs:
    n = _le(modulus)
    if n.bit_length() != BYTE_LEN * 8:
        raise SRPError("SRP modulus has the wrong size")
    g = 2
    x = _le(hashed_password)
    b_pub = _le(server_ephemeral)
    if b_pub % n == 0:
        raise SRPError("bad server ephemeral")
    k = _le(expand_hash(_to_le(g) + modulus)) % n
    while True:
        a = client_secret or (secrets.randbits(BYTE_LEN * 8) % (n - 1))
        if a.bit_length() < 256:
            if client_secret:
                raise SRPError("client secret too small")
            continue
        a_pub = pow(g, a, n)
        a_bytes = _to_le(a_pub)
        u = _le(expand_hash(a_bytes + server_ephemeral))
        if u != 0 or client_secret:
            break
    base = (b_pub - k * pow(g, x, n)) % n
    exponent = (u * x + a) % (n - 1)
    shared = pow(base, exponent, n)
    s_bytes = _to_le(shared)
    proof = expand_hash(a_bytes + server_ephemeral + s_bytes)
    server_proof = expand_hash(a_bytes + proof + s_bytes)
    return SRPProofs(a_bytes, proof, server_proof)
