"""Compatibility module: Dropbox now lives in dropbox_provider.py (+ dropbox_api.py) and Gofile in
gofile_provider.py. Older imports keep working through these re-exports."""

from services.cloud_providers.dropbox_provider import (  # noqa: F401
    DropboxCloudProvider,
    download_dropbox_link,
)
from services.cloud_providers.gofile_provider import GoFileCloudProvider, download_gofile_link  # noqa: F401
