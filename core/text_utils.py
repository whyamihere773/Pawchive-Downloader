"""
Text formatting and cleaning utilities.
Handles mojibake repair, invisible unicode stripping, HTML entity unescaping,
and filesystem name sanitization across Kemono, Coomer, Bunkr, and third-party providers.
"""
import html
import re
from typing import Any, Optional

INVISIBLE_CHARS_PATTERN = re.compile(
    r'[\ufeff\u200b-\u200f\u2028-\u202f\u2060-\u206f\u00ad\ufffd]'
)
MOJIBAKE_MARKERS = ('ï»¿', 'ðŸ', 'â€™', 'â€œ', 'â€”', 'Ã©', 'Ã', 'ð')
_CREATOR_HANDLE_SUFFIX_RE = re.compile(r'\s*\(@[^)]+\)\s*$')


def clean_text(text: Optional[str]) -> str:
    """
    Cleans, repairs and formats raw display text:
    1. Unescapes HTML entities (e.g. &amp;, &#39;, &quot;)
    2. Repairs mojibake (e.g. UTF-8 erroneously decoded as Latin-1 or CP1252)
    3. Strips zero-width, invisible formatting, and BOM characters (e.g. \\ufeff, \\u200b)
    4. Normalizes whitespace and trims
    """
    if not text:
        return ""

    # 1. Unescape HTML entities
    s = html.unescape(str(text))

    # 2. Repair mojibake if UTF-8 was decoded as Latin-1 / CP1252
    if any(m in s for m in MOJIBAKE_MARKERS):
        for enc in ('latin1', 'cp1252'):
            try:
                fixed = s.encode(enc).decode('utf-8')
                s = fixed
                break
            except (UnicodeEncodeError, UnicodeDecodeError):
                pass

    # 3. Strip zero-width / invisible / BOM formatting
    s = INVISIBLE_CHARS_PATTERN.sub('', s)
    s = s.replace('ï»¿', '')

    # 4. Collapse consecutive whitespace
    s = re.sub(r'[ \t\r\n]+', ' ', s).strip()
    return s


def sanitize_filesystem_name(name: Optional[str], fallback: str = "item", max_len: int = 180) -> str:
    """
    Sanitizes text for safe use as a directory or file name on Windows / Unix:
    - Cleans mojibake and invisible characters via clean_text
    - Replaces forbidden filesystem characters (\\ / : * ? \" < > |) with underscores
    - Trims trailing periods, spaces, and limits length
    """
    cleaned = clean_text(name)
    if not cleaned:
        return fallback

    # Replace paired angle-bracketed text with square brackets (e.g. '<Shark Protocol>' -> '[Shark Protocol]')
    safe = re.sub(r'<([^<>]+)>', r'[\1]', cleaned)
    # Replace forbidden filesystem characters
    safe = re.sub(r'[\\/*?:"<>|]', '_', safe)
    safe = re.sub(r'_+', '_', safe).strip(" ._\t\r\n")

    if max_len and len(safe) > max_len:
        safe = safe[:max_len].strip(" ._")

    return safe or fallback


_WINDOWS_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def safe_file_name(name: Optional[str], fallback: str = "file", max_len: int = 200) -> str:
    """One file name that always stays inside its folder.

    For names chosen by other people (Telegram uploaders, album sites): any folder part is dropped
    ("..\\..\\x.bat" -> "x.bat", "C:\\Windows\\y.exe" -> "y.exe"), characters Windows or Linux refuse
    are replaced (":" would otherwise write into a hidden NTFS stream), and reserved Windows device
    names such as CON or NUL.txt get a prefix.
    """
    raw = str(name or "").replace("\\", "/").split("/")[-1]
    safe = sanitize_filesystem_name(raw, fallback=fallback, max_len=max_len)
    if safe.split(".", 1)[0].upper() in _WINDOWS_RESERVED_NAMES:
        safe = "_" + safe
    return safe


_HTML_TAG_NAMES = (
    "a|abbr|address|area|article|aside|audio|b|base|bdi|bdo|big|blockquote|body|br|button|"
    "canvas|caption|center|cite|code|col|colgroup|data|datalist|dd|del|details|dfn|dialog|"
    "dir|div|dl|dt|em|embed|fieldset|figcaption|figure|font|footer|form|frame|frameset|"
    "h[1-6]|head|header|hgroup|hr|html|i|iframe|img|input|ins|kbd|label|legend|li|link|"
    "main|map|mark|marquee|menu|meta|meter|nav|noframes|noscript|object|ol|optgroup|option|"
    "output|p|param|picture|pre|progress|q|rp|rt|ruby|s|samp|script|search|section|select|"
    "small|source|span|strike|strong|style|sub|summary|sup|svg|table|tbody|td|template|"
    "textarea|tfoot|th|thead|time|title|tr|track|tt|u|ul|var|video|wbr"
)
_HTML_BOOL_ATTRS = (
    "controls|autoplay|loop|muted|playsinline|disabled|checked|readonly|hidden|open|"
    "defer|async|required|selected|multiple|novalidate|itemscope|download|reversed|ismap"
)
_HTML_COMMENT_RE = re.compile(r'<!--[\s\S]*?-->')
_HTML_ATTR_PART = rf'(?:[a-zA-Z_:][a-zA-Z0-9_.:-]*\s*=\s*(?:"[^"]*"|\'[^\']*\'|[^\s"\'=<>`]+)|(?:{_HTML_BOOL_ATTRS})\b)'
_HTML_CLOSING_TAG_RE = re.compile(rf'</({_HTML_TAG_NAMES})\s*>', re.IGNORECASE)
_HTML_ATTR_OPEN_TAG_RE = re.compile(rf'<({_HTML_TAG_NAMES})(?:\s+{_HTML_ATTR_PART})+\s*/?>', re.IGNORECASE)
_HTML_BARE_OPEN_TAG_RE = re.compile(rf'<({_HTML_TAG_NAMES})\s*/?>', re.IGNORECASE)
_HTML_ALWAYS_BARE_VOID = frozenset({"br", "hr", "wbr"})


def strip_html_tags_safe(text: Optional[str], repl: str = "", assume_html: bool = False) -> str:
    """Strip actual HTML tags and comments while preserving non-HTML angle-bracketed text
    such as post titles like '<Shark Protocol> 1-3p', '<A Great Story>', or '<Video> Clip 1'."""
    if not text:
        return ""
    s = str(text)
    if "<" not in s or ">" not in s:
        return s

    had_definite_html = bool(assume_html)

    if "<!--" in s:
        s_new, n = _HTML_COMMENT_RE.subn(repl, s)
        if n:
            s = s_new
            had_definite_html = True

    closing_tags = {m.group(1).lower() for m in _HTML_CLOSING_TAG_RE.finditer(s)}
    if closing_tags:
        s = _HTML_CLOSING_TAG_RE.sub(repl, s)
        had_definite_html = True

    s_new, n = _HTML_ATTR_OPEN_TAG_RE.subn(repl, s)
    if n:
        s = s_new
        had_definite_html = True

    def _replace_bare(m: re.Match) -> str:
        tag = m.group(1).lower()
        if tag in _HTML_ALWAYS_BARE_VOID or tag in closing_tags or had_definite_html:
            return repl
        return m.group(0)

    return _HTML_BARE_OPEN_TAG_RE.sub(_replace_bare, s)


def strip_html_tags(html_str: Optional[str]) -> str:
    """
    Converts HTML markup into clean readable plaintext:
    - Converts <br>, <p>, <div>, <li> to proper linebreaks
    - Strips remaining HTML tags while preserving non-HTML angle-bracketed text
    - Unescapes HTML entities (&#x27;, &quot;, &amp;, etc.)
    - Removes invisible unicode and repairs mojibake
    - Collapses excessive blank lines
    """
    if not html_str:
        return ""
    text = str(html_str)
    # Replace line breaks and structural tags
    text, n1 = re.subn(r'<br\s*/?>', '\n', text, flags=re.IGNORECASE)
    text, n2 = re.subn(r'</p\s*>', '\n\n', text, flags=re.IGNORECASE)
    text, n3 = re.subn(r'</div\s*>', '\n', text, flags=re.IGNORECASE)
    text, n4 = re.subn(r'<li\s*>', '\n• ', text, flags=re.IGNORECASE)
    # Strip any remaining actual HTML tags without deleting angle-bracketed title text
    text = strip_html_tags_safe(text, repl="", assume_html=bool(n1 or n2 or n3 or n4))
    # Unescape HTML entities
    text = html.unescape(text)
    # Strip invisible formatting characters
    text = INVISIBLE_CHARS_PATTERN.sub('', text)
    text = text.replace('ï»¿', '')
    # Collapse 3+ consecutive newlines to 2
    text = re.sub(r'\n{3,}', '\n\n', text)
    return text.strip()


def strip_creator_handle(name: Optional[str]) -> str:
    """Return a creator display name without a trailing ' (@handle)' disambiguation suffix."""
    cleaned = clean_text(name)
    if not cleaned:
        return ""
    return _CREATOR_HANDLE_SUFFIX_RE.sub("", cleaned).strip() or cleaned


def format_creator_display_name(
    display_name: Optional[str],
    handle: Optional[str] = None,
    fallback: str = "",
) -> str:
    """Format a creator's display name and unique handle as 'Display (@handle)' when both exist and differ.

    Prevents folder/name collisions between creators who share a common display name (e.g. 'Max').
    """
    disp = clean_text(display_name)
    hdl = clean_text(handle).lstrip("@").strip()
    fb = clean_text(fallback)
    if not disp:
        return hdl or fb
    if hdl and disp.lower() != hdl.lower():
        if not _CREATOR_HANDLE_SUFFIX_RE.search(disp) and f"(@{hdl.lower()})" not in disp.lower():
            return f"{disp} (@{hdl})"
    return disp


def format_profile_creator_name(profile: Any, fallback: str = "") -> str:
    """Resolve a disambiguated creator display name from a profile/creator API dictionary."""
    fb = clean_text(fallback)
    if not isinstance(profile, dict):
        return fb
    raw_disp = clean_text(profile.get("displayName"))
    raw_name = clean_text(profile.get("name"))
    raw_handle = clean_text(profile.get("username") or profile.get("handle"))
    if raw_disp:
        if raw_name and _CREATOR_HANDLE_SUFFIX_RE.search(raw_name):
            return raw_name
        handle = raw_handle or raw_name
        return format_creator_display_name(raw_disp, handle, fallback=fb)
    if raw_name:
        return format_creator_display_name(raw_name, raw_handle, fallback=fb)
    return raw_handle or clean_text(profile.get("user")) or fb


def is_creator_name_downgrade(current: Optional[str], candidate: Optional[str]) -> bool:
    """Return True if replacing `current` with `candidate` would strip a '(@handle)' disambiguator."""
    cur = clean_text(current)
    cand = clean_text(candidate)
    if not cur or not cand:
        return False
    if not _CREATOR_HANDLE_SUFFIX_RE.search(cur):
        return False
    if _CREATOR_HANDLE_SUFFIX_RE.search(cand):
        return False
    return strip_creator_handle(cur).lower() == cand.lower()
