"""
Gofile website token (`X-Website-Token`) for non-Premium folder listings.

gofile.io signs every folder listing made from its website with a token computed by
`/js/wt.obf.js`: sha256 over the browser's user agent, language, the account token, a 4-hour
time bucket and a secret. Gofile rotates that secret server-side, and requests signed with a
retired secret can get the IP banned, so the secret is never hardcoded here. The current script
is downloaded (cached for at most an hour; Gofile keeps accepting a rotated secret for more than
6 hours) and its recipe is read *statically*: the obfuscated string table is decoded in Python
and the order of the hashed parts is taken from the generator's source. Nothing from the script
is ever executed. If its structure is not recognised, listing fails with a clear message instead
of sending a guessed token.
"""

from __future__ import annotations

import ast
import base64
import hashlib
import operator
import re
import threading
import time
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import unquote, urljoin

from core.logger import logger

WT_SCRIPT_PATHS = ("/js/wt.obf.js", "/dist/js/wt.obf.js")
GOFILE_SITE = "https://gofile.io"
RECIPE_TTL_S = 60 * 60          # well under Gofile's 6 h acceptance window for an old secret

_ALPHA = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789+/="
_STD = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/="
_JS_STR = r"'(?:[^'\\]|\\.)*'"
_ARITH_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
_PROXY_OPS = {"+", "-", "*", "/", "%"}


class GofileWtError(RuntimeError):
    """The website token could not be produced safely (script missing or structure changed)."""


# ── String-table decoding (obfuscator.io "rc4" encoding) ──────────────────────

def _js_unescape(lit: str) -> str:
    body = lit[1:-1]
    out: List[str] = []
    i = 0
    while i < len(body):
        c = body[i]
        if c == "\\" and i + 1 < len(body):
            n = body[i + 1]
            if n == "x":
                out.append(chr(int(body[i + 2:i + 4], 16)))
                i += 4
                continue
            if n == "u":
                out.append(chr(int(body[i + 2:i + 6], 16)))
                i += 6
                continue
            out.append({"n": "\n", "t": "\t", "r": "\r", "0": "\0"}.get(n, n))
            i += 2
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _js_quote(s: str) -> str:
    return "'" + s.replace("\\", "\\\\").replace("'", "\\'") + "'"


def _ob_b64(s: str) -> str:
    t = s.translate(str.maketrans(_ALPHA, _STD)).rstrip("=")
    t += "=" * (-len(t) % 4)
    raw = base64.b64decode(t)
    return unquote("".join(f"%{b:02x}" for b in raw), encoding="utf-8", errors="replace")


def _rc4(data: str, key: str) -> str:
    s = list(range(256))
    j = 0
    for i in range(256):
        j = (j + s[i] + ord(key[i % len(key)])) % 256
        s[i], s[j] = s[j], s[i]
    i = j = 0
    out: List[str] = []
    for ch in data:
        i = (i + 1) % 256
        j = (j + s[i]) % 256
        s[i], s[j] = s[j], s[i]
        out.append(chr(ord(ch) ^ s[(s[i] + s[j]) % 256]))
    return "".join(out)


def _js_parse_int(s: str) -> float:
    m = re.match(r"\s*([+-]?\d+)", s)
    return int(m.group(1)) if m else float("nan")


def _safe_arith(expr: str) -> float:
    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in _ARITH_OPS:
            return _ARITH_OPS[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
            v = ev(n.operand)
            return -v if isinstance(n.op, ast.USub) else v
        raise ValueError("unsupported expression")
    return ev(ast.parse(expr, mode="eval"))


class ObfuscatedScript:
    """Decodes an obfuscator.io script's string table without running it."""

    def __init__(self, src: str):
        self.src = src
        m = re.search(r"function (\w+)\(\)\{var \w+=\[((?:" + _JS_STR + r",?)+)\];", src)
        if not m:
            raise GofileWtError("string table not found")
        self.table_fn = m.group(1)
        self.table = [_js_unescape(x) for x in re.findall(_JS_STR, m.group(2))]
        m = re.search(r"function (\w+)\((\w+),\w+\)\{\2=\2-(0x[0-9a-f]+);var \w+=" + re.escape(self.table_fn), src)
        if not m:
            raise GofileWtError("string decoder not found")
        self.dec_fn, self.offset = m.group(1), int(m.group(3), 16)
        self._rotate()

    def decode(self, idx: int, key: str) -> str:
        return _rc4(_ob_b64(self.table[idx - self.offset]), key)

    def _rotate(self) -> None:
        m = re.search(
            r"\(function\(\w+,\w+\)\{var (\w+)=" + re.escape(self.dec_fn)
            + r",\w+=\w+\(\);while\(!!\[\]\)\{try\{var \w+=(.*?);if\(\w+===\w+\)break;.*?\}\("
            + re.escape(self.table_fn) + r",(0x[0-9a-f]+)\)\)", self.src, re.S)
        if not m:
            return              # no rotation step: the table is already in order
        alias, expr, target = m.group(1), m.group(2), int(m.group(3), 16)
        call = re.compile(r"parseInt\(" + re.escape(alias) + r"\((0x[0-9a-f]+),(" + _JS_STR + r")\)\)")

        def _num(mm):
            v = _js_parse_int(self.decode(int(mm.group(1), 16), _js_unescape(mm.group(2))))
            if v != v:
                raise ValueError("NaN")
            return f"({v})"

        for _ in range(len(self.table)):
            try:
                arith = call.sub(_num, expr)
                arith = re.sub(r"0x[0-9a-f]+", lambda h: str(int(h.group(0), 16)), arith)
                if _safe_arith(arith) == target:
                    return
            except Exception:
                pass
            self.table.append(self.table.pop(0))
        raise GofileWtError("string table order not found")

    def readable(self) -> str:
        """The source with every decoder call replaced by its string, and all strings un-escaped."""
        aliases = {self.dec_fn}
        changed = True
        while changed:
            changed = False
            for a in list(aliases):
                for b in re.findall(r"(\w+)=" + re.escape(a) + r"[,;]", self.src):
                    if b not in aliases:
                        aliases.add(b)
                        changed = True
        pat = re.compile(r"\b(" + "|".join(map(re.escape, sorted(aliases))) + r")\((0x[0-9a-f]+),(" + _JS_STR + r")\)")
        out = pat.sub(lambda m: _js_quote(self.decode(int(m.group(2), 16), _js_unescape(m.group(3)))), self.src)
        return re.sub(_JS_STR, lambda m: _js_quote(_js_unescape(m.group(0))), out)


# ── Recipe extraction from the readable generator ─────────────────────────────

@dataclass(frozen=True)
class WtRecipe:
    """How the website token is built: parts are 'ua', 'lang', 'token', 'bucket' or ('lit', text)."""
    parts: Tuple[object, ...]
    bucket_seconds: float

    def token_for(self, account_token: str, user_agent: str, language: str, now: Optional[float] = None) -> str:
        bucket = str(int((time.time() if now is None else now) / self.bucket_seconds))
        values = {"ua": user_agent, "lang": language, "token": account_token, "bucket": bucket}
        raw = "".join(values[p] if isinstance(p, str) else p[1] for p in self.parts)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _matching(src: str, start: int, open_ch: str, close_ch: str) -> int:
    """Index of the bracket closing the one at `start` (string literals skipped)."""
    depth = 0
    i = start
    while i < len(src):
        c = src[i]
        if c == "'":
            m = re.compile(_JS_STR).match(src, i)
            i = m.end() if m else i + 1
            continue
        if c == open_ch:
            depth += 1
        elif c == close_ch:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise GofileWtError("unbalanced source")


def _expr_end(src: str, start: int) -> int:
    """End of the expression starting at `start`: the first top-level `;`, `,` or closing bracket."""
    depth = 0
    i = start
    lit = re.compile(_JS_STR)
    while i < len(src):
        c = src[i]
        if c == "'":
            m = lit.match(src, i)
            i = m.end() if m else i + 1
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            if depth == 0:
                return i
            depth -= 1
        elif c in ";," and depth == 0:
            return i
        i += 1
    return len(src)


def _split_args(s: str) -> List[str]:
    args, depth, cur, i = [], 0, [], 0
    while i < len(s):
        c = s[i]
        if c == "'":
            m = re.compile(_JS_STR).match(s, i)
            cur.append(m.group(0))
            i = m.end()
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        if c == "," and depth == 0:
            args.append("".join(cur))
            cur = []
        else:
            cur.append(c)
        i += 1
    args.append("".join(cur))
    return [a.strip() for a in args]


def _inline_proxies(expr: str, proxy_name: str, proxies: Dict[str, Tuple[str, str]]) -> str:
    """Replace `P['key'](a,b)` helper calls with plain infix / call syntax."""
    head = re.compile(re.escape(proxy_name) + r"\[('(?:[^'\\]|\\.)*')\]\(")
    for _ in range(500):
        m = head.search(expr)
        if not m:
            return expr
        key = _js_unescape(m.group(1))
        if key not in proxies:
            raise GofileWtError(f"unknown helper {key!r}")
        end = _matching(expr, m.end() - 1, "(", ")")
        args = _split_args(expr[m.end():end])
        kind, op = proxies[key]
        if kind == "binop" and len(args) == 2:
            rep = f"({args[0]}{op}{args[1]})"
        elif kind == "call" and len(args) >= 1:
            rep = f"{args[0]}({','.join(args[1:])})"
        else:
            raise GofileWtError("unexpected helper arguments")
        expr = expr[:m.start()] + rep + expr[end + 1:]
    raise GofileWtError("helper nesting too deep")


def extract_recipe(script_src: str) -> WtRecipe:
    """Read the website-token recipe from Gofile's wt.obf.js source (never executes it)."""
    text = ObfuscatedScript(script_src).readable()
    m = re.search(r"function generateWT\((\w+)\)\{", text)
    if not m:
        raise GofileWtError("generateWT not found")
    token_var = m.group(1)
    body = text[m.end() - 1:_matching(text, m.end() - 1, "{", "}") + 1]

    # Helper object: {'k':function(a,b){return a+b;}, 'k2':function(a,b){return a(b);}, 'k3':'4|1|0'}
    proxies: Dict[str, Tuple[str, str]] = {}
    proxy_strings: Dict[str, str] = {}          # 'k': 'text' entries (secret pieces, case orders)
    proxy_name = ""
    pm = re.search(r"(\w+)=\{('(?:[^'\\]|\\.)*':)", body)
    if pm:
        proxy_name = pm.group(1)
        obj_start = pm.end() - len(pm.group(2)) - 1
        obj = body[obj_start + 1:_matching(body, obj_start, "{", "}")]
        for entry in _split_args(obj):
            sm = re.fullmatch(r"('(?:[^'\\]|\\.)*'):(" + _JS_STR + r")", entry)
            if sm:
                proxy_strings[_js_unescape(sm.group(1))] = sm.group(2)
                continue
            em = re.match(r"('(?:[^'\\]|\\.)*'):function\(([\w,]+)\)\{return (.*);\}$", entry, re.S)
            if not em:
                continue
            key, params, ret = _js_unescape(em.group(1)), em.group(2).split(","), em.group(3).strip()
            if len(params) >= 1 and ret == f"{params[0]}({','.join(params[1:])})":
                proxies[key] = ("call", "")
            elif len(params) == 2:
                om = re.fullmatch(re.escape(params[0]) + r"\s*([+\-*/%])\s*" + re.escape(params[1]), ret)
                if om and om.group(1) in _PROXY_OPS:
                    proxies[key] = ("binop", om.group(1))

    def flat(expr: str) -> Optional[str]:
        if not proxy_name:
            return expr
        try:
            expr = _inline_proxies(expr, proxy_name, proxies)
        except GofileWtError:
            return None
        # P['k'] holding a plain string -> that string
        return re.sub(re.escape(proxy_name) + r"\[(" + _JS_STR + r")\](?!\s*\()",
                      lambda m: proxy_strings.get(_js_unescape(m.group(1)), m.group(0)), expr)

    roles: Dict[str, str] = {token_var: "token"}
    bucket_seconds = 0.0
    concat_expr = ""
    hashed_var = ""
    # Only literals, names, brackets and +. Each alternative can match a piece of text in one way only
    # (a name must end at a non-word character), so a mismatch fails fast instead of backtracking
    # for minutes — a regex holds the interpreter lock, so that froze the whole window.
    concat_shape = re.compile(r"(?:" + _JS_STR + r"|\w+(?!\w)|[\s()+])+")
    for dm in re.finditer(r"(?:\bvar |,)(\w+)=(?!=)", body):
        var = dm.group(1)
        e = flat(body[dm.end():_expr_end(body, dm.end())])
        if e is None:
            continue
        e = e.strip()
        if re.fullmatch(r"navigator\['userAgent'\]", e):
            roles[var] = "ua"
        elif re.fullmatch(r"navigator\['language'\](?:\|\|'')?", e):
            roles[var] = "lang"
        elif "Date['now']()" in e and "Math['floor']" in e:
            divisors = [float(int(x, 16) if x.startswith("0x") else x) for x in re.findall(r"/\s*(0x[0-9a-f]+|\d+(?:\.\d+)?)", e)]
            ms = 1.0
            for d in divisors:
                ms *= d
            if ms <= 1:
                raise GofileWtError("time bucket not understood")
            bucket_seconds = ms / 1000.0
            roles[var] = "bucket"
        elif concat_shape.fullmatch(e) and re.search(r"\b" + re.escape(token_var) + r"\b", e):
            concat_expr, hashed_var = e, var
    returns = []
    for rm in re.finditer(r"\breturn ", body):
        r = flat(body[rm.end():_expr_end(body, rm.end())])
        if r is not None:
            returns.append(r.strip())
    if not hashed_var or not any(re.fullmatch(r"_sha256\(" + re.escape(hashed_var) + r"\)", r) for r in returns):
        raise GofileWtError("hash step not recognised")
    if not bucket_seconds:
        raise GofileWtError("time bucket not found")

    parts: List[object] = []
    for tok in re.findall(_JS_STR + r"|\w+|[^\s()+]", concat_expr):
        if tok.startswith("'"):
            parts.append(("lit", _js_unescape(tok)))
        elif tok in roles:
            parts.append(roles[tok])
        else:
            raise GofileWtError(f"unknown part {tok!r} in the signed text")
    if parts.count("token") != 1 or "bucket" not in parts or not any(isinstance(p, tuple) for p in parts):
        raise GofileWtError("signed text not understood")
    if "function _sha256" not in text or "0x6a09e667" not in text or "0x428a2f98" not in text:
        raise GofileWtError("hash function is not SHA-256")
    return WtRecipe(tuple(parts), bucket_seconds)


# ── Live recipe cache ─────────────────────────────────────────────────────────

_lock = threading.Lock()
_cached: Optional[WtRecipe] = None
_cached_at = 0.0


def get_recipe(fetch_text: Callable[[str], Optional[str]], *, force: bool = False) -> WtRecipe:
    """Return the current recipe, downloading wt.obf.js again at most once an hour.

    `fetch_text(url)` returns the body of a GET (or None) — the caller's session (proxy, user agent).
    """
    global _cached, _cached_at
    with _lock:
        if not force and _cached is not None and time.monotonic() - _cached_at < RECIPE_TTL_S:
            return _cached
        last_err: Optional[Exception] = None
        urls = [GOFILE_SITE + p for p in WT_SCRIPT_PATHS]
        tried = set()
        while urls:
            url = urls.pop(0)
            if url in tried:
                continue
            tried.add(url)
            try:
                src = fetch_text(url)
                if src and "generateWT" in src:
                    recipe = extract_recipe(src)
                    _cached, _cached_at = recipe, time.monotonic()
                    logger.debug(f"[GoFile] Website signing recipe loaded from {url} ({len(recipe.parts)} parts).", category="cloud")
                    return recipe
            except GofileWtError as e:
                last_err = e
            except Exception as e:  # network
                last_err = e
            if not urls and len(tried) == len(WT_SCRIPT_PATHS):
                # The script moved: look for it on the home page
                try:
                    home = fetch_text(GOFILE_SITE + "/") or ""
                    for src_path in re.findall(r"<script[^>]+src=\"([^\"]*wt[^\"]*\.js[^\"]*)\"", home):
                        urls.append(urljoin(GOFILE_SITE + "/", src_path))
                except Exception as e:
                    last_err = e
        _cached = None
        raise GofileWtError(
            "Gofile changed how its website signs folder requests, so free/guest folder listing is paused "
            "to keep your IP safe. Log in with a Gofile Premium account, or update Pawchive Downloader."
            + (f" ({last_err})" if last_err else ""))


def clear_cache() -> None:
    global _cached, _cached_at
    with _lock:
        _cached, _cached_at = None, 0.0
