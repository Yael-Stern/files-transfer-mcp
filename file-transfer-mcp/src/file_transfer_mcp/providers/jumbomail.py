"""Placeholder for JUMBOmail.

As of the research for this project (Dec 2026) no public, documented API for uploading and
sending transfers was found, so this provider is intentionally NOT implemented rather than
guessing at undocumented endpoints. If JUMBOmail publishes an official API (or grants one
via a business account), implement the five methods of TransferProvider here and set
FTM_PROVIDER=jumbomail - no other code needs to change.
"""

from __future__ import annotations

from pathlib import Path

from ..errors import TransferError
from ..models import RemoteFile, ShareOutcome
from .base import ByteProgress, TransferProvider

_MSG = (
    "The JUMBOmail provider is not available: no official public API was found. "
    "Use FTM_PROVIDER=drive, or implement this provider once an official API exists."
)


class JumboMailProvider(TransferProvider):
    name = "jumbomail"

    def _unavailable(self):
        raise TransferError("provider_unavailable", _MSG)

    def create_container(self, name: str) -> tuple[str, str]:
        self._unavailable()

    def create_folder(self, name: str, parent_id: str) -> str:
        self._unavailable()

    def upload_file(
        self, local_path: Path, parent_id: str, remote_name: str | None = None,
        progress: ByteProgress | None = None,
    ) -> RemoteFile:
        self._unavailable()

    def share(self, container_id: str, emails: list[str], message: str) -> list[ShareOutcome]:
        self._unavailable()

    def get_link(self, container_id: str) -> str:
        self._unavailable()
