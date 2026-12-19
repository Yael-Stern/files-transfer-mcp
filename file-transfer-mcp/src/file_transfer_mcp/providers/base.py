"""Provider interface. The MCP tools and the service only talk to this abstraction."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Callable

from ..models import RemoteFile, ShareOutcome

ByteProgress = Callable[[int, int], None]  # (bytes_sent, bytes_total)


class TransferProvider(ABC):
    name: str = "base"

    @abstractmethod
    def create_container(self, name: str) -> tuple[str, str]:
        """Create the top-level container (folder). Returns (container_id, link)."""

    @abstractmethod
    def create_folder(self, name: str, parent_id: str) -> str:
        """Create a sub-folder. Returns its id."""

    @abstractmethod
    def upload_file(
        self,
        local_path: Path,
        parent_id: str,
        remote_name: str | None = None,
        progress: ByteProgress | None = None,
    ) -> RemoteFile:
        """Upload one file into parent_id."""

    @abstractmethod
    def share(self, container_id: str, emails: list[str], message: str) -> list[ShareOutcome]:
        """Grant the recipients access to the container and notify them."""

    @abstractmethod
    def get_link(self, container_id: str) -> str:
        """Return the link to the container."""
