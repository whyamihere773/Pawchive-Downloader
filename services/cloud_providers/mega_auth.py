"""
Mega.nz Zero-Knowledge Account Authentication & Session Client.

Implements Mega's modern API v2 (PBKDF2-HMAC-SHA512 + salt via `us0`) and legacy API v1
(`prepare_key` + `stringhash`) client-side authentication, optional 2FA/TOTP (`mfa`),
RSA `csid` session decryption, live session/quota validation (`ug` + `uq`), and clean
server-side logout (`sml`) using only stdlib + `pycryptodome` + `requests`.

Passwords are NEVER persisted — only the decrypted session ID (`sid`) and optional
account metadata are stored inside the DPAPI-encrypted `AuthManager` vault.
"""

from __future__ import annotations

import base64
import hashlib
import random
import struct
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

import requests

from core.logger import logger

try:
    from Crypto.Cipher import AES
    PYCRYPTODOME_AVAILABLE = True
except ImportError:
    AES = None
    PYCRYPTODOME_AVAILABLE = False

MEGA_API_URL = "https://g.api.mega.co.nz"
MEGA_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36"
)

# Authoritative Mega.nz JSON-RPC error codes
MEGA_ERROR_MESSAGES: Dict[int, str] = {
    -1: "Mega internal server error (EINTERNAL).",
    -2: "Invalid request arguments (EARGS).",
    -3: "Mega server temporarily busy — retrying (EAGAIN).",
    -4: "Too many Mega API requests — rate limited (ERATELIMIT).",
    -5: "Upload/action failed (EFAILED).",
    -6: "Too many concurrent IP requests (ETOOMANY).",
    -7: "File range error (ERANGE).",
    -8: "Mega link or token expired (EEXPIRED).",
    -9: "File, folder, or account not found — invalid email/password or deleted link (ENOENT).",
    -10: "Circular link error (ECIRCULAR).",
    -11: "Access denied — account permission or login required (EACCESS).",
    -12: "Resource already exists (EEXIST).",
    -13: "Incomplete request (EINCOMPLETE).",
    -14: "Decryption key invalid (EKEY).",
    -15: "Mega session expired or invalid (ESID). Please log in again in Settings → Accounts.",
    -16: "Account or link blocked/suspended by Mega (EBLOCKED).",
    -17: "Mega transfer quota exceeded (EOVERQUOTA).",
    -18: "Resource temporarily unavailable — please retry shortly (ETEMPUNAVAIL).",
    -19: "Too many concurrent download connections (ETOOMANYCONNECTIONS).",
    -24: "Account would exceed transfer quota (EGOINGOVERQUOTA).",
    -26: "2FA / Authenticator code required for this Mega account (EMFAREQUIRED).",
}

_MEGA_ACCOUNT_TIERS: Dict[int, str] = {
    0: "Free",
    1: "Pro I",
    2: "Pro II",
    3: "Pro III",
    4: "Pro Lite",
    10: "Pro Flexi",
    11: "Business",
}

_SEQ_LOCK = threading.Lock()
_SEQ_NO = random.randint(100000, 999999999)


def next_mega_seq_id() -> int:
    """Return a thread-safe monotonically increasing Mega API request sequence number."""
    global _SEQ_NO
    with _SEQ_LOCK:
        _SEQ_NO += 1
        return _SEQ_NO


def mega_error_message(code: Any) -> str:
    """Return a clear, user-friendly description for a Mega integer error code."""
    try:
        ic = int(code)
    except (TypeError, ValueError):
        return f"Unexpected Mega API error ({code})."
    return MEGA_ERROR_MESSAGES.get(ic, f"Mega API returned error code {ic}.")


def b64url_decode(data: str) -> bytes:
    """Decode Mega's unpadded URL-safe base64 string into raw bytes."""
    s = (data or "").strip().replace("-", "+").replace("_", "/")
    s += "=" * (-len(s) % 4)
    return base64.b64decode(s)


def b64url_encode(raw: bytes) -> str:
    """Encode raw bytes into Mega's unpadded URL-safe base64 format."""
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _aes_ecb_encrypt(data: bytes, key_bytes: bytes) -> bytes:
    if not PYCRYPTODOME_AVAILABLE or AES is None:
        raise RuntimeError("pycryptodome is required for Mega authentication.")
    padded_len = ((len(data) + 15) // 16) * 16
    if len(data) != padded_len:
        data = data.ljust(padded_len, b"\x00")
    cipher = AES.new(key_bytes, AES.MODE_ECB)
    return cipher.encrypt(data)


def _aes_ecb_decrypt(data: bytes, key_bytes: bytes) -> bytes:
    if not PYCRYPTODOME_AVAILABLE or AES is None:
        raise RuntimeError("pycryptodome is required for Mega authentication.")
    padded_len = ((len(data) + 15) // 16) * 16
    if len(data) != padded_len:
        data = data.ljust(padded_len, b"\x00")
    cipher = AES.new(key_bytes, AES.MODE_ECB)
    return cipher.decrypt(data)


def _prepare_v1_key(password_bytes: bytes) -> bytes:
    """Legacy Mega API v1 password key derivation (65,536 rounds AES-ECB)."""
    if not PYCRYPTODOME_AVAILABLE or AES is None:
        raise RuntimeError("pycryptodome is required for Mega authentication.")
    padded = password_bytes + b"\x00" * (-len(password_bytes) % 16)
    if not padded:
        padded = b"\x00" * 16
    chunks = [padded[i : i + 16] for i in range(0, len(padded), 16)]
    ciphers = [AES.new(c, AES.MODE_ECB) for c in chunks]
    pkey = struct.pack(">4I", 0x93C467E3, 0x7DB0C7A4, 0xD1BE3F81, 0x0152CB56)
    for _ in range(0x10000):
        for c in ciphers:
            pkey = c.encrypt(pkey)
    return pkey


def _v1_stringhash(email_lower: str, aes_key: bytes) -> str:
    """Legacy Mega API v1 email hash (`uh`)."""
    raw = email_lower.encode("utf-8")
    padded = raw + b"\x00" * (-len(raw) % 4)
    s32 = list(struct.unpack(f">{len(padded) // 4}I", padded))
    h32 = [0, 0, 0, 0]
    for i, val in enumerate(s32):
        h32[i & 3] ^= val
    h_bytes = struct.pack(">4I", *h32)
    cipher = AES.new(aes_key, AES.MODE_ECB)
    for _ in range(0x4000):
        h_bytes = cipher.encrypt(h_bytes)
    h32_out = struct.unpack(">4I", h_bytes)
    uh_bytes = struct.pack(">2I", h32_out[0], h32_out[2])
    return b64url_encode(uh_bytes)


def _derive_v2_keys(password: str, salt_b64: str) -> Tuple[bytes, str]:
    """Modern Mega API v2 password stretching via PBKDF2-HMAC-SHA512 (100,000 iterations)."""
    salt_bytes = b64url_decode(salt_b64)
    derived = hashlib.pbkdf2_hmac(
        "sha512",
        password.encode("utf-8"),
        salt_bytes,
        100000,
        dklen=32,
    )
    password_aes_key = derived[:16]
    user_hash = b64url_encode(derived[16:])
    return password_aes_key, user_hash


def _parse_mpi(buf: bytes, offset: int = 0) -> Tuple[int, int]:
    """Parse one Mega big-endian Multi-Precision Integer (2-byte bit length + payload)."""
    if offset + 2 > len(buf):
        raise ValueError("Truncated Mega MPI header.")
    bit_len = (buf[offset] << 8) | buf[offset + 1]
    byte_len = (bit_len + 7) // 8
    end = offset + 2 + byte_len
    if end > len(buf):
        raise ValueError("Truncated Mega MPI body.")
    val = int.from_bytes(buf[offset + 2 : end], "big")
    return val, end


def decrypt_mega_csid(csid_b64: str, privk_b64: str, master_key: bytes) -> str:
    """Decrypt Mega's RSA-encrypted session ID (`csid`) using the AES-ECB encrypted `privk`."""
    enc_privk = b64url_decode(privk_b64)
    dec_privk = _aes_ecb_decrypt(enc_privk, master_key)

    # Mega packs 4 RSA private key MPIs in order: [p, q, d, u]
    limbs: List[int] = []
    pos = 0
    for _ in range(4):
        val, pos = _parse_mpi(dec_privk, pos)
        limbs.append(val)
    p, q, d = limbs[0], limbs[1], limbs[2]
    modulus = p * q
    if modulus <= 0 or d <= 0:
        raise ValueError("Invalid decrypted Mega RSA private key.")

    enc_sid_int, _ = _parse_mpi(b64url_decode(csid_b64), 0)
    # Fast CRT-equivalent or direct Python big-int modular exponentiation
    dec_sid_int = pow(enc_sid_int, d, modulus)
    hex_sid = f"{dec_sid_int:x}"
    if len(hex_sid) % 2:
        hex_sid = "0" + hex_sid
    sid_bytes = bytes.fromhex(hex_sid)
    if len(sid_bytes) < 43:
        sid_bytes = sid_bytes.rjust(43, b"\x00")
    return b64url_encode(sid_bytes[:43])


def mega_api_request(
    payload: List[Dict[str, Any]],
    *,
    sid: str = "",
    extra_params: Optional[Dict[str, Any]] = None,
    session: Optional[requests.Session] = None,
    timeout: int = 20,
    max_retries: int = 3,
) -> Any:
    """Send a JSON-RPC command array to `https://g.api.mega.co.nz/cs` with transient `-3` backoff."""
    sess = session or requests.Session()
    headers = {
        "User-Agent": MEGA_USER_AGENT,
        "Content-Type": "application/json",
    }

    last_err: Optional[Exception] = None
    for attempt in range(max(1, max_retries)):
        params: Dict[str, Any] = {"id": next_mega_seq_id()}
        if sid:
            params["sid"] = sid
        if extra_params:
            params.update(extra_params)

        try:
            resp = sess.post(
                f"{MEGA_API_URL}/cs",
                params=params,
                json=payload,
                headers=headers,
                timeout=timeout,
            )
            if resp.status_code == 402:
                return {"_http_error": 402}
            resp.raise_for_status()
            data = resp.json()
            # Transient server busy (-3 EAGAIN) or temporarily unavailable (-18)
            first_code = data if isinstance(data, int) else (data[0] if isinstance(data, list) and data and isinstance(data[0], int) else None)
            if first_code in (-3, -18) and attempt + 1 < max_retries:
                time.sleep(0.8 * (attempt + 1))
                continue
            return data
        except Exception as e:
            last_err = e
            if attempt + 1 < max_retries:
                time.sleep(0.8 * (attempt + 1))
                continue
            raise
    if last_err is not None:
        raise last_err
    return -1


def _format_bytes_human(num_bytes: int) -> str:
    val = float(max(0, int(num_bytes or 0)))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024.0 or unit == "TB":
            return f"{val:.1f} {unit}" if unit != "B" else f"{int(val)} B"
        val /= 1024.0
    return f"{val:.1f} TB"


def login_mega_account(
    email: str,
    password: str,
    mfa_code: str = "",
    *,
    session: Optional[requests.Session] = None,
) -> Tuple[bool, str, Dict[str, Any]]:
    """
    Authenticate directly against Mega.nz using zero-knowledge API v2 (or v1 fallback).
    Supports optional 6-digit 2FA/TOTP codes (`mfa_code`).

    Returns `(ok, message, details)` where `details` contains `sid`, `username`,
    `master_key_b64`, `account_type`, and optional quota info on success.
    """
    if not PYCRYPTODOME_AVAILABLE:
        return False, "pycryptodome is required for Mega.nz authentication.", {}

    clean_email = (email or "").strip().lower()
    clean_password = password or ""
    clean_mfa = "".join(ch for ch in (mfa_code or "").strip() if ch.isdigit())

    if not clean_email or "@" not in clean_email:
        return False, "Please enter a valid Mega.nz account email address.", {}
    if not clean_password:
        return False, "Please enter your Mega.nz account password.", {}

    sess = session or requests.Session()
    try:
        # 1. Pre-login (`us0`) to detect account version (v1 vs v2) and fetch PBKDF2 salt
        pre_res = mega_api_request([{"a": "us0", "user": clean_email}], session=sess, timeout=15)
        if isinstance(pre_res, dict) and pre_res.get("_http_error") == 402:
            return (
                False,
                "MEGA.nz requires web sign-in verification (HTTP 402). Click 'Sign In' to log in via the in-app MEGA.nz window — your session will be saved automatically.",
                {"error_code": 402, "web_login_required": True},
            )
        if isinstance(pre_res, int):
            return False, mega_error_message(pre_res), {"error_code": pre_res}
        if not isinstance(pre_res, list) or not pre_res or isinstance(pre_res[0], int):
            code = pre_res[0] if (isinstance(pre_res, list) and pre_res) else -1
            return False, mega_error_message(code), {"error_code": code}

        pre_obj = pre_res[0] if isinstance(pre_res[0], dict) else {}
        version = int(pre_obj.get("v") or 1)
        salt_b64 = str(pre_obj.get("s") or "").strip()

        if version == 2 and salt_b64:
            password_aes_key, user_hash = _derive_v2_keys(clean_password, salt_b64)
        else:
            password_aes_key = _prepare_v1_key(clean_password.encode("utf-8"))
            user_hash = _v1_stringhash(clean_email, password_aes_key)

        # 2. Authenticate (`us`) with derived zero-knowledge user hash (+ optional 2FA code)
        login_cmd: Dict[str, Any] = {
            "a": "us",
            "user": clean_email,
            "uh": user_hash,
        }
        if clean_mfa:
            login_cmd["mfa"] = clean_mfa

        login_res = mega_api_request([login_cmd], session=sess, timeout=20)
        if isinstance(login_res, dict) and login_res.get("_http_error") == 402:
            return (
                False,
                "MEGA.nz requires web sign-in verification (HTTP 402). Click 'Sign In' to log in via the in-app MEGA.nz window — your session will be saved automatically.",
                {"error_code": 402, "web_login_required": True},
            )
        if isinstance(login_res, int):
            return False, mega_error_message(login_res), {"error_code": login_res, "mfa_required": login_res == -26}
        if not isinstance(login_res, list) or not login_res:
            return False, "Unexpected empty response from Mega.nz login API.", {}

        resp_obj = login_res[0]
        if isinstance(resp_obj, int):
            if resp_obj == -26:
                return (
                    False,
                    "2FA code required for this Mega.nz account. Enter your 6-digit authenticator code and click Log In again.",
                    {"error_code": -26, "mfa_required": True},
                )
            if resp_obj == -9:
                return False, "Invalid Mega.nz email, password, or 2FA code.", {"error_code": -9}
            return False, mega_error_message(resp_obj), {"error_code": resp_obj}

        if not isinstance(resp_obj, dict) or not resp_obj.get("k"):
            return False, "Mega.nz login response did not include account key material.", {}

        # 3. Decrypt master key & session ID (`csid` via RSA or `tsid`)
        master_key = _aes_ecb_decrypt(b64url_decode(resp_obj["k"]), password_aes_key)[:16]
        sid = ""
        if resp_obj.get("csid") and resp_obj.get("privk"):
            sid = decrypt_mega_csid(resp_obj["csid"], resp_obj["privk"], master_key)
        elif resp_obj.get("tsid"):
            sid = str(resp_obj["tsid"]).strip()

        if not sid:
            return False, "Mega.nz authenticated, but failed to derive a session ID.", {}

        # 4. Query live account/quota summary (`ug` + `uq`) to confirm session works
        val_ok, val_msg, val_details = validate_mega_session(sid, session=sess)
        account_email = str(val_details.get("email") or clean_email)
        account_type = str(val_details.get("account_type") or "Mega")
        details: Dict[str, Any] = {
            "sid": sid,
            "username": account_email,
            "email": account_email,
            "master_key_b64": b64url_encode(master_key),
            "account_type": account_type,
            "api_version": version,
            "storage_used": int(val_details.get("storage_used") or 0),
            "storage_total": int(val_details.get("storage_total") or 0),
        }
        logger.success(
            f"[MegaAuth] Logged into Mega.nz ({account_type}) as {account_email} (API v{version}).",
            category="auth",
        )
        summary_msg = val_msg if val_ok else f"Logged into Mega.nz as {account_email}!"
        return True, summary_msg, details

    except requests.exceptions.Timeout:
        return False, "Mega.nz login timed out. Check your internet connection and retry.", {}
    except Exception as e:
        logger.error(f"[MegaAuth] Login failed: {e}", category="auth")
        return False, f"Mega.nz login error: {e}", {}


def validate_mega_session(
    sid: str,
    *,
    session: Optional[requests.Session] = None,
) -> Tuple[bool, str, Dict[str, Any]]:
    """Verify an existing Mega.nz session ID (`sid`) and retrieve account tier & storage quota."""
    clean_sid = (sid or "").strip()
    if not clean_sid:
        return False, "No Mega.nz session token stored.", {}

    try:
        res = mega_api_request(
            [{"a": "ug"}, {"a": "uq", "xfer": 1, "strg": 1}],
            sid=clean_sid,
            session=session,
            timeout=15,
            max_retries=2,
        )
        if isinstance(res, int):
            return False, mega_error_message(res), {"error_code": res}
        if not isinstance(res, list) or not res:
            return False, "Unexpected response while verifying Mega.nz session.", {}

        ug = res[0]
        if isinstance(ug, int):
            return False, mega_error_message(ug), {"error_code": ug}

        email = str((ug if isinstance(ug, dict) else {}).get("email") or "").strip()
        uq = res[1] if len(res) > 1 and isinstance(res[1], dict) else {}
        utype = int(uq.get("utype") or 0)
        account_type = _MEGA_ACCOUNT_TIERS.get(utype, f"Pro ({utype})" if utype > 0 else "Free")
        cstrg = int(uq.get("cstrg") or 0)
        mstrg = int(uq.get("mstrg") or 0)
        mxfer = int(uq.get("mxfer") or 0)

        parts: List[str] = [f"Mega.nz active ({account_type})"]
        if email:
            parts[0] = f"Mega.nz active ({email} · {account_type})"
        if mstrg > 0:
            parts.append(f"Storage: {_format_bytes_human(cstrg)} / {_format_bytes_human(mstrg)}")
        if mxfer > 0:
            parts.append(f"Transfer quota: {_format_bytes_human(mxfer)}")

        return True, " — ".join(parts), {
            "username": email,
            "email": email,
            "account_type": account_type,
            "storage_used": cstrg,
            "storage_total": mstrg,
            "transfer_quota": mxfer,
        }
    except Exception as e:
        return False, f"Mega.nz connection check failed: {e}", {}


def logout_mega_session(sid: str) -> bool:
    """Best-effort server-side Mega session invalidation (`sml`)."""
    clean_sid = (sid or "").strip()
    if not clean_sid:
        return True
    try:
        mega_api_request([{"a": "sml"}], sid=clean_sid, timeout=8, max_retries=1)
        logger.debug("[MegaAuth] Server-side Mega.nz session closed (sml).", category="auth")
        return True
    except Exception:
        return False


def get_active_mega_sid() -> str:
    """Return the active Mega.nz session ID (`sid`) from the encrypted AuthManager vault, or ''."""
    try:
        from core.auth_manager import auth_manager
        return str(auth_manager.get_credential("mega", "token") or "").strip()
    except Exception:
        return ""
