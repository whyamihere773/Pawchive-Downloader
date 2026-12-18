"""One error vocabulary for every cloud host.

Providers raise these; the shared runner and the queue decide what happens next:
* CloudRateLimited   — wait a little (seconds/minutes) and carry on in the same run;
* CloudQuotaExceeded — a free-tier quota ran out: the link is parked in the waiting list and resumed
                       when the quota resets (after an app restart too);
* CloudError         — everything else, with a `kind` that says whether retrying can help.
"""

from __future__ import annotations

import time
from typing import Optional

# kinds of CloudError
NOT_FOUND = "not_found"          # deleted / expired / wrong link
PASSWORD = "password"            # needs (another) password
AUTH_REQUIRED = "auth_required"  # needs a signed-in account
FORBIDDEN = "forbidden"          # refused for good (virus flag, owner blocked downloads…)
TRANSIENT = "transient"          # network trouble / server busy: trying again can work
CANCELLED = "cancelled"
UNSUPPORTED = "unsupported"      # a link or format this app can't handle (yet)


class CloudError(Exception):
    def __init__(self, message: str, *, kind: str = TRANSIENT, http_status: int = 0):
        super().__init__(message)
        self.kind = kind
        self.http_status = http_status

    @property
    def retryable(self) -> bool:
        return self.kind == TRANSIENT


class CloudRateLimited(CloudError):
    """The host asked us to slow down for a short while."""

    def __init__(self, message: str = "rate limited", retry_after_s: Optional[float] = None, http_status: int = 429):
        super().__init__(message, kind=TRANSIENT, http_status=http_status)
        self.retry_after_s = retry_after_s


class CloudQuotaExceeded(CloudError):
    """A quota that resets later ran out (daily transfer, per-file download quota, link bandwidth).

    scope: what is exhausted, so other links keep going —
        "ip" / "account:<id>" (everything from this host), "file:<id>" (one file), "link:<id>" (one share link).
    until_ts: wall-clock time (epoch seconds) when trying again makes sense.
    """

    def __init__(self, provider: str, scope: str, until_ts: float, reason: str, http_status: int = 0):
        super().__init__(reason, kind=TRANSIENT, http_status=http_status)
        self.provider = provider
        self.scope = scope or "ip"
        self.until_ts = float(until_ts)
        self.reason = reason

    @classmethod
    def after(cls, provider: str, scope: str, seconds: float, reason: str, http_status: int = 0) -> "CloudQuotaExceeded":
        return cls(provider, scope, time.time() + max(60.0, float(seconds)), reason, http_status)

    @property
    def wait_s(self) -> float:
        return max(0.0, self.until_ts - time.time())

    def describe_wait(self) -> str:
        return describe_duration(self.wait_s)


def describe_duration(seconds: float) -> str:
    s = int(max(0, seconds))
    if s < 90:
        return f"{s} s"
    if s < 5400:
        return f"{round(s / 60)} min"
    h, m = divmod(round(s / 60), 60)
    return f"{h} h {m:02d} min" if m else f"{h} h"
