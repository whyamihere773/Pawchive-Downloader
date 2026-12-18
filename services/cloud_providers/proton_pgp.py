"""The small part of OpenPGP (RFC 4880 / RFC 6637) that Proton Drive public links need — decryption only.

* ASCII armor, packet parsing (old/new format, partial lengths)
* secret keys locked with a passphrase (S2K simple/salted/iterated, AES/CAST5-free, SHA-1 checksum)
* public-key session keys: ECDH Curve25519 (Proton's default) and RSA (older keys)
* password session keys (SKESK v4)
* integrity-protected data (SEIPD v1 + MDC), compressed (ZIP/ZLIB/BZip2) and literal data
* RFC 9580 additions newer Proton clients write: v6 public-key session-key packets (ECDH Curve25519
  and native X25519, for v4 keys), and AEAD-encrypted data (SEIPD v2: AES with GCM / OCB / EAX)

Signatures are not verified (the content is still authenticated by the MDC / AEAD tags / the block
hashes Proton lists). Anything else (e.g. v6 keys) is reported as unsupported, never guessed.
Built on pycryptodome (already an app dependency).
"""

from __future__ import annotations

import base64
import bz2
import hashlib
import re
import zlib
from dataclasses import dataclass, field
from typing import Iterable, List, Optional, Sequence, Tuple, Union

from Crypto.Cipher import AES, PKCS1_v1_5
from Crypto.PublicKey import RSA

BytesLike = Union[bytes, bytearray]


class PGPError(Exception):
    pass


_SYM_KEY_LEN = {7: 16, 8: 24, 9: 32}           # AES-128/192/256
_HASHES = {1: "md5", 2: "sha1", 3: "ripemd160", 8: "sha256", 9: "sha384", 10: "sha512", 11: "sha224"}
_CV25519_OID = bytes.fromhex("2b060104019755010501")
_X25519_ALGO_V6 = 25                           # native X25519 (RFC 9580)
_AEAD_NONCE_LEN = {1: 16, 2: 15, 3: 12}         # EAX, OCB, GCM
_SEIPD_V2_TAG = 0xD2                            # new-format header byte of packet 18, part of the AD


# ── armor & packets ──────────────────────────────────────────────────────────
def dearmor(data: Union[str, bytes]) -> bytes:
    if isinstance(data, (bytes, bytearray)):
        if not bytes(data).lstrip().startswith(b"-----BEGIN"):
            return bytes(data)
        data = bytes(data).decode("ascii", "replace")
    text = str(data).replace("\r", "")
    m = re.search(r"-----BEGIN PGP [^-]+-----\n(.*?)-----END PGP", text, re.S)
    if not m:
        raise PGPError("not an armored OpenPGP block")
    body = m.group(1)
    if "\n\n" in body:                                    # skip armor headers
        body = body.split("\n\n", 1)[1]
    lines = [ln.strip() for ln in body.split("\n") if ln.strip() and not ln.strip().startswith("=")]
    return base64.b64decode("".join(lines))


def _new_len(data: bytes, i: int) -> Tuple[int, int, bool]:
    b0 = data[i]
    if b0 < 192:
        return b0, i + 1, False
    if b0 < 224:
        return ((b0 - 192) << 8) + data[i + 1] + 192, i + 2, False
    if b0 == 255:
        return int.from_bytes(data[i + 1:i + 5], "big"), i + 5, False
    return 1 << (b0 & 0x1F), i + 1, True                 # partial body length


def packets(data: bytes) -> List[Tuple[int, bytes]]:
    out: List[Tuple[int, bytes]] = []
    i = 0
    n = len(data)
    while i < n:
        tagb = data[i]
        if not tagb & 0x80:
            raise PGPError("bad packet header")
        if tagb & 0x40:                                   # new format
            tag = tagb & 0x3F
            i += 1
            body = bytearray()
            while True:
                ln, i, partial = _new_len(data, i)
                body += data[i:i + ln]
                i += ln
                if not partial:
                    break
            out.append((tag, bytes(body)))
        else:                                             # old format
            tag = (tagb >> 2) & 0x0F
            lt = tagb & 3
            i += 1
            if lt == 0:
                ln, i = data[i], i + 1
            elif lt == 1:
                ln, i = int.from_bytes(data[i:i + 2], "big"), i + 2
            elif lt == 2:
                ln, i = int.from_bytes(data[i:i + 4], "big"), i + 4
            else:
                ln = n - i
            out.append((tag, data[i:i + ln]))
            i += ln
    return out


def _mpi(buf: bytes, i: int) -> Tuple[bytes, int]:
    bits = int.from_bytes(buf[i:i + 2], "big")
    ln = (bits + 7) // 8
    return buf[i + 2:i + 2 + ln], i + 2 + ln


# ── S2K & CFB ────────────────────────────────────────────────────────────────
def _s2k(spec: bytes, i: int, passphrase: bytes, key_len: int) -> Tuple[bytes, int]:
    kind = spec[i]
    hash_name = _HASHES.get(spec[i + 1])
    if hash_name is None:
        raise PGPError(f"unsupported S2K hash {spec[i + 1]}")
    i += 2
    salt = b""
    count = 0
    if kind == 0:
        pass
    elif kind == 1:
        salt, i = spec[i:i + 8], i + 8
    elif kind == 3:
        salt, c = spec[i:i + 8], spec[i + 8]
        count = (16 + (c & 15)) << ((c >> 4) + 6)
        i += 9
    else:
        raise PGPError(f"unsupported S2K type {kind}")
    out = b""
    preload = 0
    while len(out) < key_len:
        h = hashlib.new(hash_name)
        h.update(b"\x00" * preload)
        data = salt + passphrase
        if kind == 3:
            total = max(count, len(data))
            full, rem = divmod(total, len(data))
            h.update(data * full + data[:rem])
        else:
            h.update(data)
        out += h.digest()
        preload += 1
    return out[:key_len], i


def _cfb_decrypt(key: bytes, iv: bytes, data: bytes) -> bytes:
    return AES.new(key, AES.MODE_CFB, iv=iv, segment_size=128).decrypt(data)


# ── keys ─────────────────────────────────────────────────────────────────────
@dataclass
class _Key:
    algo: int
    key_id: bytes
    fingerprint: bytes
    public: dict
    secret: dict = field(default_factory=dict)


def _parse_public(body: bytes) -> Tuple[_Key, int]:
    if body[0] != 4:
        raise PGPError(f"OpenPGP v{body[0]} keys aren't supported yet")
    algo = body[5]
    i = 6
    pub: dict = {}
    if algo in (1, 2, 3):                                 # RSA
        pub["n"], i = _mpi(body, i)
        pub["e"], i = _mpi(body, i)
    elif algo == _X25519_ALGO_V6:                          # native X25519: 32 raw bytes
        pub["point"] = body[i:i + 32]
        i += 32
    elif algo in (18, 22, 19):                            # ECDH / EdDSA / ECDSA
        oid_len = body[i]
        pub["oid"] = body[i + 1:i + 1 + oid_len]
        i += 1 + oid_len
        pub["point"], i = _mpi(body, i)
        if algo == 18:
            kdf_len = body[i]
            pub["kdf"] = body[i + 1:i + 1 + kdf_len]
            i += 1 + kdf_len
    else:
        raise PGPError(f"unsupported public-key algorithm {algo}")
    pub_body = body[:i]
    fp = hashlib.sha1(b"\x99" + len(pub_body).to_bytes(2, "big") + pub_body).digest()
    return _Key(algo, fp[-8:], fp, pub), i


def unlock_keys(armored_or_binary: Union[str, bytes], passphrase: Union[str, bytes]) -> List[_Key]:
    """Every (sub)key of a secret key, unlocked. Raises PGPError for a wrong passphrase."""
    pw = passphrase.encode("utf-8") if isinstance(passphrase, str) else bytes(passphrase)
    keys: List[_Key] = []
    for tag, body in packets(dearmor(armored_or_binary)):
        if tag not in (5, 7):
            continue
        key, i = _parse_public(body)
        usage = body[i]
        i += 1
        if usage == 0:
            secret = body[i:]
        else:
            if usage not in (254, 255):
                raise PGPError("unsupported secret-key protection")
            sym = body[i]
            klen = _SYM_KEY_LEN.get(sym)
            if klen is None:
                raise PGPError(f"unsupported cipher {sym} for the secret key")
            kek, i = _s2k(body, i + 1, pw, klen)
            iv, i = body[i:i + 16], i + 16
            plain = _cfb_decrypt(kek, iv, body[i:])
            if usage == 254:
                secret, check = plain[:-20], plain[-20:]
                if hashlib.sha1(secret).digest() != check:
                    raise PGPError("wrong passphrase for the key")
            else:
                secret, check = plain[:-2], plain[-2:]
                if (sum(secret) & 0xFFFF).to_bytes(2, "big") != check:
                    raise PGPError("wrong passphrase for the key")
        j = 0
        if key.algo in (1, 2, 3):
            for name in ("d", "p", "q", "u"):
                key.secret[name], j = _mpi(secret, j)
        elif key.algo == _X25519_ALGO_V6:
            key.secret["raw"] = bytes(secret[:32])         # little-endian, not an MPI
        else:
            key.secret["d"], j = _mpi(secret, j)
        keys.append(key)
    if not keys:
        raise PGPError("no secret key found")
    return keys


# ── session keys ─────────────────────────────────────────────────────────────
def _aes_unwrap(kek: bytes, wrapped: bytes) -> bytes:
    """RFC 3394 AES key unwrap."""
    n = len(wrapped) // 8 - 1
    a = wrapped[:8]
    r = [wrapped[8 * (i + 1):8 * (i + 2)] for i in range(n)]
    ecb = AES.new(kek, AES.MODE_ECB)
    for j in range(5, -1, -1):
        for i in range(n, 0, -1):
            t = (n * j + i).to_bytes(8, "big")
            b = ecb.decrypt(bytes(x ^ y for x, y in zip(a, t)) + r[i - 1])
            a, r[i - 1] = b[:8], b[8:]
    if a != b"\xa6" * 8:
        raise PGPError("key unwrap failed (wrong key)")
    return b"".join(r)


def _x25519(secret_le: bytes, point: bytes) -> bytes:
    from Crypto.Protocol.DH import import_x25519_private_key, import_x25519_public_key, key_agreement
    priv = import_x25519_private_key(secret_le)
    pub = import_x25519_public_key(point)
    return key_agreement(static_priv=priv, static_pub=pub, kdf=lambda z: z)


def _x25519_native_session(key: _Key, body: bytes, i: int, v3: bool) -> Tuple[int, bytes]:
    """RFC 9580 X25519: HKDF-SHA256 key-encryption key, AES-128 key wrap, no checksum or padding."""
    from Crypto.Hash import SHA256
    from Crypto.Protocol.KDF import HKDF
    eph = body[i:i + 32]
    size = body[i + 32]
    rest = body[i + 33:i + 33 + size]
    algo, wrapped = (rest[0], rest[1:]) if v3 else (0, rest)
    shared = _x25519(key.secret["raw"], eph)
    kek = HKDF(eph + key.public["point"] + shared, 16, b"", SHA256, context=b"OpenPGP X25519")
    return algo, _aes_unwrap(kek, wrapped)


def _ecdh_session(key: _Key, body: bytes, i: int) -> bytes:
    eph, i = _mpi(body, i)
    wlen = body[i]
    wrapped = body[i + 1:i + 1 + wlen]
    if key.public.get("oid") != _CV25519_OID:
        raise PGPError("only Curve25519 ECDH keys are supported")
    secret = key.secret["d"].rjust(32, b"\x00")[::-1]    # stored big-endian, X25519 wants little-endian
    shared = _x25519(secret, eph[1:])
    kdf = key.public["kdf"]                               # 0x01, hash id, cipher id
    hash_name = _HASHES[kdf[1]]
    klen = _SYM_KEY_LEN[kdf[2]]
    oid = key.public["oid"]
    param = (bytes([len(oid)]) + oid + bytes([18]) + b"\x03" + kdf + b"Anonymous Sender    " + key.fingerprint)
    kek = hashlib.new(hash_name, b"\x00\x00\x00\x01" + shared + param).digest()[:klen]
    m = _aes_unwrap(kek, wrapped)
    pad = m[-1]
    if pad < 1 or pad > 8 or m[-pad:] != bytes([pad]) * pad:
        raise PGPError("bad session-key padding")
    return m[:-pad]


def _rsa_session(key: _Key, body: bytes, i: int) -> bytes:
    c, _ = _mpi(body, i)
    n = int.from_bytes(key.public["n"], "big")
    e = int.from_bytes(key.public["e"], "big")
    d = int.from_bytes(key.secret["d"], "big")
    p = int.from_bytes(key.secret["p"], "big")
    q = int.from_bytes(key.secret["q"], "big")
    rsa = RSA.construct((n, e, d, p, q))
    m = PKCS1_v1_5.new(rsa).decrypt(c.rjust((n.bit_length() + 7) // 8, b"\x00"), None)
    if m is None:
        raise PGPError("RSA session key decryption failed")
    return m


def _check_session(m: bytes) -> Tuple[int, bytes]:
    algo, key, csum = m[0], m[1:-2], m[-2:]
    if (sum(key) & 0xFFFF).to_bytes(2, "big") != csum:
        raise PGPError("session-key checksum mismatch")
    if algo not in _SYM_KEY_LEN or len(key) != _SYM_KEY_LEN[algo]:
        raise PGPError(f"unsupported session cipher {algo}")
    return algo, key


def session_key_from_pkesk(body: bytes, keys: Sequence[_Key]) -> Tuple[int, bytes]:
    """(cipher, key). A v6 packet doesn't name the cipher: cipher 0 = take it from the v2 data packet."""
    version = body[0]
    if version == 3:
        key_id, algo, i = body[1:9], body[9], 10
        wanted = (lambda k: key_id in (b"\x00" * 8, k.key_id))
    elif version == 6:
        n = body[1]                                       # 0 = anonymous recipient
        fp = body[3:2 + n] if n else b""
        algo, i = body[2 + n], 3 + n
        wanted = (lambda k: not fp or fp == k.fingerprint)
    else:
        raise PGPError(f"v{version} encrypted-session-key packets aren't supported yet")
    last: Optional[Exception] = None
    for k in keys:
        if k.algo != algo or not wanted(k):
            continue
        try:
            if algo == _X25519_ALGO_V6:
                sym, key = _x25519_native_session(k, body, i, v3=(version == 3))
                if version == 3 and (sym not in _SYM_KEY_LEN or len(key) != _SYM_KEY_LEN[sym]):
                    raise PGPError(f"unsupported session cipher {sym}")
                return sym, key
            raw = _ecdh_session(k, body, i) if algo == 18 else _rsa_session(k, body, i)
            if version == 3:
                return _check_session(raw)
            key, csum = raw[:-2], raw[-2:]                # v6: no cipher octet in front
            if (sum(key) & 0xFFFF).to_bytes(2, "big") != csum or len(key) not in (16, 24, 32):
                raise PGPError("session-key checksum mismatch")
            return 0, key
        except PGPError as e:
            last = e
    raise last or PGPError("none of the keys can open this message")


def session_key_from_skesk(body: bytes, password: bytes) -> Tuple[int, bytes]:
    if body[0] != 4:
        raise PGPError(f"v{body[0]} password packets aren't supported yet")
    sym = body[1]
    klen = _SYM_KEY_LEN.get(sym)
    if klen is None:
        raise PGPError(f"unsupported cipher {sym}")
    key, i = _s2k(body, 2, password, klen)
    rest = body[i:]
    if not rest:
        return sym, key
    plain = _cfb_decrypt(key, b"\x00" * 16, rest)
    algo, sk = plain[0], plain[1:]
    if algo not in _SYM_KEY_LEN or len(sk) != _SYM_KEY_LEN[algo]:
        raise PGPError("wrong password")
    return algo, sk


# ── data ─────────────────────────────────────────────────────────────────────
def _decrypt_seipd_v2(body: bytes, key: bytes) -> bytes:
    """RFC 9580 §5.13.2: HKDF-derived message key, chunked AEAD, then a final tag over the length."""
    from Crypto.Hash import SHA256
    from Crypto.Protocol.KDF import HKDF
    if len(body) < 4 + 32 + 16:
        raise PGPError("truncated encrypted data")
    cipher, aead, c = body[1], body[2], body[3]
    klen, nlen = _SYM_KEY_LEN.get(cipher), _AEAD_NONCE_LEN.get(aead)
    if klen is None or nlen is None or c > 16:
        raise PGPError(f"unsupported AEAD data (cipher {cipher}, mode {aead})")
    if len(key) != klen:
        raise PGPError("wrong session key length for the data")
    info = bytes([_SEIPD_V2_TAG, 2, cipher, aead, c])
    okm = HKDF(key, klen + nlen - 8, body[4:36], SHA256, context=info)
    mkey, iv = okm[:klen], okm[klen:]
    mode = {1: AES.MODE_EAX, 2: AES.MODE_OCB, 3: AES.MODE_GCM}[aead]
    chunk = 1 << (c + 6)
    enc, final_tag = body[36:-16], body[-16:]
    out: List[bytes] = []
    pos = idx = 0
    try:
        while pos < len(enc):
            piece = enc[pos:pos + chunk + 16]
            if len(piece) <= 16 and pos:
                raise PGPError("truncated encrypted data")
            dec = AES.new(mkey, mode, nonce=iv + idx.to_bytes(8, "big"), mac_len=16)
            dec.update(info)
            out.append(dec.decrypt_and_verify(piece[:-16], piece[-16:]))
            pos += len(piece)
            idx += 1
        total = sum(len(x) for x in out)
        fin = AES.new(mkey, mode, nonce=iv + idx.to_bytes(8, "big"), mac_len=16)
        fin.update(info + total.to_bytes(8, "big"))
        fin.decrypt_and_verify(b"", final_tag)
    except ValueError:
        raise PGPError("the data was modified or damaged, or the key is wrong (AEAD check failed)")
    return b"".join(out)


def _decrypt_seipd(body: bytes, algo: int, key: bytes) -> bytes:
    if body[0] == 2:
        return _decrypt_seipd_v2(body, key)
    if body[0] != 1:
        raise PGPError(f"v{body[0]} encrypted data isn't supported")
    if algo not in _SYM_KEY_LEN:
        raise PGPError(f"unsupported cipher {algo}")
    plain = _cfb_decrypt(key, b"\x00" * 16, body[1:])
    if plain[14:16] != plain[16:18]:                     # the prefix repeats its last two bytes
        raise PGPError("wrong session key (quick check failed)")
    if len(plain) < 40 or plain[-22:-20] != b"\xd3\x14" or hashlib.sha1(plain[:-20]).digest() != plain[-20:]:
        raise PGPError("the data was modified or damaged (integrity check failed)")
    return plain[18:-22]


def _literal(data: bytes, depth: int = 0) -> bytes:
    if depth > 4:
        raise PGPError("too deeply nested message")
    for tag, body in packets(data):
        if tag == 11:
            nlen = body[1]
            return body[2 + nlen + 4:]
        if tag == 8:
            algo, comp = body[0], body[1:]
            if algo == 0:
                inner = comp
            elif algo == 1:
                inner = zlib.decompress(comp, -15)
            elif algo == 2:
                inner = zlib.decompress(comp)
            elif algo == 3:
                inner = bz2.decompress(comp)
            else:
                raise PGPError(f"unsupported compression {algo}")
            return _literal(inner, depth + 1)
    raise PGPError("no data in the message")


def decrypt_message(message: Union[str, bytes], *, keys: Iterable[_Key] = (), password: Optional[Union[str, bytes]] = None,
                    session_key: Optional[Tuple[int, bytes]] = None) -> bytes:
    """The plaintext of an OpenPGP message, opened with a key, a password or a known session key."""
    pk = list(keys)
    pw = password.encode("utf-8") if isinstance(password, str) else password
    sk = session_key
    data_body = None
    for tag, body in packets(dearmor(message)):
        if sk is None and tag == 1 and pk:
            try:
                sk = session_key_from_pkesk(body, pk)
            except PGPError:
                continue
        elif sk is None and tag == 3 and pw is not None:
            try:
                sk = session_key_from_skesk(body, pw)
            except PGPError:
                continue
        elif tag == 18:
            data_body = body
        elif tag == 20:
            raise PGPError("AEAD-encrypted data isn't supported yet")
    if data_body is None:
        raise PGPError("no encrypted data in the message")
    if sk is None:
        raise PGPError("no key or password can open this message")
    return _literal(_decrypt_seipd(data_body, sk[0], sk[1]))


def session_key_from_packet(packet: Union[str, bytes], keys: Iterable[_Key]) -> Tuple[int, bytes]:
    """A content key packet (base64 or binary PKESK) opened with a node key."""
    raw = base64.b64decode(packet) if isinstance(packet, str) else bytes(packet)
    for tag, body in packets(raw):
        if tag == 1:
            return session_key_from_pkesk(body, list(keys))
    raise PGPError("no session key packet")


def raw_packets(data: bytes) -> List[Tuple[int, bytes]]:
    """(tag, packet bytes including its header) — e.g. to split a message into key packet and data."""
    out: List[Tuple[int, bytes]] = []
    i, n = 0, len(data)
    while i < n:
        start, tagb = i, data[i]
        if tagb & 0x40:
            tag = tagb & 0x3F
            i += 1
            while True:
                ln, i, partial = _new_len(data, i)
                i += ln
                if not partial:
                    break
        else:
            tag, lt = (tagb >> 2) & 0x0F, tagb & 3
            i += 1
            if lt == 0:
                ln, i = data[i], i + 1
            elif lt == 1:
                ln, i = int.from_bytes(data[i:i + 2], "big"), i + 2
            elif lt == 2:
                ln, i = int.from_bytes(data[i:i + 4], "big"), i + 4
            else:
                ln = n - i
            i += ln
        out.append((tag, data[start:i]))
    return out
