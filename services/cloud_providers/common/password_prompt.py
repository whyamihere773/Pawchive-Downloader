"""Let a cloud host say "this link needs a password" so the app can ask the user for one.

Any provider, when a link is locked and none of the passwords it was given (`passwords=` keyword)
work, calls `report_password_needed(...)`. The caller wraps `provider.download(...)` in
`watch_password()` and, when the box says so, asks the user and tries again with the password the
user typed in `passwords=`. Hosts that use `download_listed_link` only have to raise a CloudError of
kind PASSWORD; the runner reports it for them.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterator, Optional

_local = threading.local()


@dataclass
class PasswordNeed:
    needed: bool = False
    provider: str = ""
    message: str = ""
    wrong: bool = False             # passwords were tried, none worked (vs. none known at all)
    worked: str = ""                # the given password that opened the link (to save it)


@contextmanager
def watch_password() -> Iterator[PasswordNeed]:
    box = PasswordNeed()
    prev = getattr(_local, "box", None)
    _local.box = box
    try:
        yield box
    finally:
        _local.box = prev


def report_password_needed(provider: str, message: str = "", *, wrong: bool = False) -> None:
    box: Optional[PasswordNeed] = getattr(_local, "box", None)
    if box is not None and not box.needed:
        box.needed, box.provider, box.message, box.wrong = True, provider, str(message or ""), bool(wrong)


def report_password_worked(password: str) -> None:
    """One of the passwords given to the provider opened the link."""
    box: Optional[PasswordNeed] = getattr(_local, "box", None)
    if box is not None and password and not box.worked:
        box.worked = str(password)
