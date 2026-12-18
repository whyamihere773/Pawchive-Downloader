"""Proton Drive public links (drive.proton.me/urls/TOKEN#PASSWORD) — API + end-to-end decryption.

Flow (taken from Proton's open-source web client, endpoints verified to answer live):
1. GET  drive/urls/{token}/info  → SRP Modulus/ServerEphemeral/UrlPasswordSalt/SRPSession/Version, Flags
   (Flags & 1 = the owner added a custom password; Flags 2/3 = the link carries the generated part)
2. POST drive/urls/{token}/auth  {ClientProof, ClientEphemeral, SRPSession}
   → ServerProof, UID, AccessToken, Share {SharePasswordSalt, ShareKey, SharePassphrase, VolumeID, LinkID}
3. With headers x-pm-uid + Authorization: Bearer:
   POST drive/unauth/v2/volumes/{vol}/links {LinkIDs}            → Links[{Link, File, Folder}]
   GET  drive/unauth/v2/volumes/{vol}/folders/{link}/children?AnchorID=  → LinkIDs, More, AnchorID
   GET  drive/unauth/v2/volumes/{vol}/files/{link}/revisions/{rev}?PageSize=20&FromBlockIndex=N → Revision.Blocks
   (A link session's token lacks the "full" scope the plain drive/ routes need, so data calls go
   through drive/unauth/ — the same rewrite Proton's own SDK does for public links.)
   GET  {Block.BareURL} with header pm-storage-token: {Block.Token} → one encrypted block
Keys: share passphrase (password-encrypted) → share key → each node's passphrase/name encrypted to
its parent's key → node key → file content session key → blocks.
"""

from __future__ import annotations

import base64
import json
import re
import time
from dataclasses import dataclass, field
from threading import Event
from typing import Any, Dict, Iterator, List, Optional, Sequence
from urllib.parse import unquote, urlparse

import requests

from core.logger import logger
from services.cloud_providers.common.errors import (
    CANCELLED,
    FORBIDDEN,
    NOT_FOUND,
    PASSWORD,
    TRANSIENT,
    UNSUPPORTED,
    CloudError,
    CloudRateLimited,
)
from services.cloud_providers.common.http import new_session
from services.cloud_providers.common.pacing import pacer_for, parse_retry_after
from services.cloud_providers.proton_pgp import PGPError, decrypt_message, unlock_keys
from services.cloud_providers.proton_srp import (
    SRPError,
    compute_key_password,
    generate_proofs,
    hash_password,
    parse_modulus,
)

PROVIDER = "proton"
LABEL = "Proton Drive"
API = "https://drive-api.proton.me"
APP_VERSION = "web-drive@5.2.0"
GENERATED_PASSWORD_LEN = 12
pacer = pacer_for(LABEL, min_interval=0.1)    # Proton's own app is far quicker; a 429 still slows everyone

_URL_RE = re.compile(r"drive\.proton\.me/urls/([A-Za-z0-9]+)", re.I)


def parse_proton_url(url: str):
    """(token, password from the #fragment) or ('', '')."""
    m = _URL_RE.search(url or "")
    if not m:
        return "", ""
    return m.group(1), unquote(urlparse(url).fragment or "")


def password_candidates(fragment: str, flags: int, extra: Sequence[str] = ()) -> List[str]:
    """Which passwords to try for this link (generated part from the URL + any custom password)."""
    custom = bool(flags & 1)
    legacy = flags in (0, 1)
    out: List[str] = []
    if legacy:
        if not custom:
            out.append(fragment)
        else:
            out.extend(p for p in extra if p)
            if fragment:
                out.append(fragment)
    else:
        generated = fragment[:GENERATED_PASSWORD_LEN]
        if not custom:
            out.append(generated)
        else:
            if len(fragment) > GENERATED_PASSWORD_LEN:
                out.append(fragment)                       # someone pasted the full password into the link
            out.extend(generated + p for p in extra if p)
    seen, uniq = set(), []
    for p in out:
        if p and p not in seen:
            seen.add(p)
            uniq.append(p)
    return uniq[:12]


def _api_error(r: requests.Response) -> CloudError:
    try:
        body = r.json() or {}
    except ValueError:
        body = {}
    code = int(body.get("Code") or 0)
    msg = str(body.get("Error") or f"HTTP {r.status_code}")
    if r.status_code == 429 or code in (2028, 85131):
        return CloudRateLimited(f"Proton Drive is rate-limiting this connection ({msg})",
                                parse_retry_after(r.headers.get("Retry-After")), 429)
    if code == 9001:
        return CloudError("Proton asks for human verification for this connection — open the link once in a "
                          "browser, then try again.", kind=FORBIDDEN, http_status=r.status_code)
    if code in (2501, 2061) or r.status_code == 404:
        return CloudError("Proton Drive says this link doesn't exist any more (deleted, expired or disabled).",
                          kind=NOT_FOUND, http_status=r.status_code)
    if code in (8002, 2026) or r.status_code == 401:
        return CloudError(f"Proton Drive refused the link password ({msg}).", kind=PASSWORD, http_status=r.status_code)
    if r.status_code >= 500:
        return CloudError(f"Proton Drive server error: {msg}", kind=TRANSIENT, http_status=r.status_code)
    return CloudError(f"Proton Drive: {msg}", kind=FORBIDDEN if r.status_code == 403 else TRANSIENT,
                      http_status=r.status_code)


@dataclass
class Node:
    volume_id: str
    link_id: str
    type: int                                   # 1 folder, 2 file
    name: str
    keys: list
    raw: Dict[str, Any] = field(default_factory=dict)

    @property
    def is_folder(self) -> bool:
        return self.type == 1


def unauth_path(path: str) -> str:
    """drive/… data routes as a public-link session must call them (drive/urls/… stay as they are)."""
    p = path.lstrip("/")
    if p.startswith(("drive/urls/", "drive/v2/urls/", "drive/unauth/")):
        return p
    return "drive/unauth/" + p[len("drive/"):] if p.startswith("drive/") else p


class ProtonPublicClient:
    def __init__(self, token: str, session: Optional[requests.Session] = None):
        self.token = token
        self.session = session or new_session({"x-pm-appversion": APP_VERSION,
                                               "Accept": "application/vnd.protonmail.v1+json"})
        self.uid = ""
        self.access_token = ""
        self.share: Dict[str, Any] = {}
        self.share_keys: list = []

    # ── transport ────────────────────────────────────────────────────────
    def _headers(self) -> Dict[str, str]:
        if self.uid:
            return {"x-pm-uid": self.uid, "Authorization": f"Bearer {self.access_token}"}
        return {}

    def call(self, method: str, path: str, *, json_body: Any = None, cancel_event: Optional[Event] = None) -> Dict[str, Any]:
        url = f"{API}/{unauth_path(path)}"
        for attempt in range(1, 6):
            if not pacer.wait(cancel_event=cancel_event):
                raise CloudError("cancelled", kind=CANCELLED)
            try:
                r = self.session.request(method, url, json=json_body, headers=self._headers(), timeout=(15, 60))
            except requests.RequestException as e:
                if attempt == 5:
                    raise CloudError(f"Proton Drive couldn't be reached ({type(e).__name__})")
                time.sleep(2.0 * attempt)
                continue
            logger.debug(f"[Proton] {method} {unauth_path(path).split('?')[0]} -> HTTP {r.status_code}", category="cloud")
            if r.status_code < 400:
                pacer.ok()
                try:
                    data = r.json()
                except ValueError:
                    raise CloudError("Proton Drive sent an unreadable answer")
                return data
            err = _api_error(r)
            if isinstance(err, CloudRateLimited):
                pacer.penalize(err.retry_after_s)
                continue
            if err.kind == TRANSIENT and attempt < 5:
                time.sleep(3.0 * attempt)
                continue
            raise err
        raise CloudRateLimited("Proton Drive keeps rate-limiting this connection", None)

    # ── session ──────────────────────────────────────────────────────────
    def info(self, cancel_event: Optional[Event] = None) -> Dict[str, Any]:
        return self.call("GET", f"drive/urls/{self.token}/info", cancel_event=cancel_event)

    def open(self, password: str, info: Dict[str, Any], cancel_event: Optional[Event] = None) -> None:
        """SRP sign-in to the link with `password`, then unlock the share key."""
        try:
            modulus = parse_modulus(info.get("Modulus") or "")
            hashed = hash_password(password, str(info.get("UrlPasswordSalt") or ""), modulus,
                                   int(info.get("Version") or 4))
            proofs = generate_proofs(modulus, hashed, base64.b64decode(info.get("ServerEphemeral") or ""))
        except (SRPError, ValueError) as e:
            raise CloudError(f"Proton Drive sign-in data was unusable: {e}", kind=UNSUPPORTED)
        res = self.call("POST", f"drive/urls/{self.token}/auth",
                        json_body={**proofs.b64(), "SRPSession": info.get("SRPSession")}, cancel_event=cancel_event)
        if base64.b64decode(res.get("ServerProof") or "") != proofs.expected_server_proof:
            raise CloudError("Proton Drive's answer couldn't be verified (server proof mismatch)", kind=FORBIDDEN)
        self.uid, self.access_token = str(res.get("UID") or ""), str(res.get("AccessToken") or "")
        self.share = dict(res.get("Share") or {})
        try:
            key_password = compute_key_password(password, str(self.share.get("SharePasswordSalt") or ""))
            passphrase = decrypt_message(self.share["SharePassphrase"], password=key_password)
            self.share_keys = unlock_keys(self.share["ShareKey"], passphrase)
        except (PGPError, KeyError) as e:
            raise CloudError(f"Proton Drive's share couldn't be decrypted ({e})", kind=UNSUPPORTED)

    # ── nodes ────────────────────────────────────────────────────────────
    def nodes(self, volume_id: str, link_ids: List[str], parent_keys: list,
              cancel_event: Optional[Event] = None) -> List[Node]:
        out: List[Node] = []
        for i in range(0, len(link_ids), 50):
            data = self.call("POST", f"drive/v2/volumes/{volume_id}/links", json_body={"LinkIDs": link_ids[i:i + 50]},
                             cancel_event=cancel_event)
            for item in data.get("Links") or []:
                node = self.decrypt_node(volume_id, item, parent_keys)
                if node is not None:
                    out.append(node)
        return out

    def decrypt_node(self, volume_id: str, item: Dict[str, Any], parent_keys: list) -> Optional[Node]:
        link = item.get("Link") or {}
        try:
            passphrase = decrypt_message(link["NodePassphrase"], keys=parent_keys)
            keys = unlock_keys(link["NodeKey"], passphrase)
            name = decrypt_message(link["Name"], keys=parent_keys).decode("utf-8", "replace")
        except (PGPError, KeyError) as e:
            logger.warning(f"[Proton] couldn't decrypt item {link.get('LinkID')}: {e}", category="cloud")
            return None
        return Node(volume_id, str(link.get("LinkID") or ""), int(link.get("Type") or 0), name, keys, item)

    def children_ids(self, volume_id: str, link_id: str, cancel_event: Optional[Event] = None) -> Iterator[str]:
        anchor = ""
        while True:
            q = f"?AnchorID={anchor}" if anchor else ""
            data = self.call("GET", f"drive/v2/volumes/{volume_id}/folders/{link_id}/children{q}", cancel_event=cancel_event)
            for lid in data.get("LinkIDs") or []:
                yield str(lid)
            if not data.get("More") or not data.get("AnchorID"):
                return
            anchor = str(data["AnchorID"])

    def blocks(self, volume_id: str, link_id: str, revision_id: str,
               cancel_event: Optional[Event] = None) -> Iterator[Dict[str, Any]]:
        index = 1
        while True:
            data = self.call("GET", f"drive/v2/volumes/{volume_id}/files/{link_id}/revisions/{revision_id}"
                                    f"?PageSize=20&FromBlockIndex={index}", cancel_event=cancel_event)
            blocks = (data.get("Revision") or {}).get("Blocks") or []
            if not blocks:
                return
            for b in blocks:
                yield b
                index = int(b.get("Index") or index) + 1


def file_size_of(node: Node) -> int:
    """The plain size from the encrypted extended attributes (0 when unknown)."""
    rev = ((node.raw.get("File") or {}).get("ActiveRevision") or {})
    xattr = rev.get("XAttr")
    if not xattr:
        return 0
    try:
        data = json.loads(decrypt_message(xattr, keys=node.keys).decode("utf-8", "replace"))
        return int(((data.get("Common") or {}).get("Size")) or 0)
    except (PGPError, ValueError, TypeError):
        return 0
