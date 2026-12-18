"""Shared building blocks for cloud providers: errors, pacing, HTTP streaming, folder trees,
the per-link runner and the restart-proof quota stores."""

from services.cloud_providers.common.errors import (  # noqa: F401
    AUTH_REQUIRED,
    CANCELLED,
    FORBIDDEN,
    NOT_FOUND,
    PASSWORD,
    TRANSIENT,
    UNSUPPORTED,
    CloudError,
    CloudQuotaExceeded,
    CloudRateLimited,
    describe_duration,
)
from services.cloud_providers.common.pacing import HostPacer, pacer_for, parse_retry_after  # noqa: F401
