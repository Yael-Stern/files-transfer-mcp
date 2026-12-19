from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def format_size(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024:
            return f"{size:.0f} B" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


@dataclass
class RemoteFile:
    remote_id: str
    name: str
    size: int
    link: str | None = None


@dataclass
class ShareOutcome:
    email: str
    ok: bool
    error: str | None = None


@dataclass
class TransferRecord:
    """Local bookkeeping for one transfer (= one remote container folder)."""

    transfer_id: str
    name: str
    provider: str
    container_id: str
    container_link: str
    status: str = "draft"  # draft -> ready -> sent | partially_sent
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)
    files: list[dict[str, Any]] = field(default_factory=list)
    folders: dict[str, str] = field(default_factory=dict)  # rel path -> remote folder id ("" = root)
    roots: dict[str, str] = field(default_factory=dict)  # top-level name -> local source path
    shares: list[dict[str, Any]] = field(default_factory=list)  # {"email","ok","error"}
    pending_token: str | None = None
    last_error: str | None = None

    @property
    def total_bytes(self) -> int:
        return sum(int(f.get("size", 0)) for f in self.files)

    def touch(self) -> None:
        self.updated_at = utc_now()

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TransferRecord":
        known = {f.name for f in dataclasses.fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})
