"""Tiny JSON-file store so transfers survive server restarts."""

from __future__ import annotations

import json
import os
import tempfile
import threading
from pathlib import Path

from .errors import TransferError
from .models import TransferRecord


class StateStore:
    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        self._lock = threading.RLock()

    def _read_all(self) -> dict[str, dict]:
        if not self._path.exists():
            return {}
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            raise TransferError(
                "state_corrupt",
                f"Cannot read the state file {self._path}: {exc}. "
                "Fix or delete it (your files on the provider are not affected).",
            ) from exc
        return data if isinstance(data, dict) else {}

    def get(self, transfer_id: str) -> TransferRecord | None:
        with self._lock:
            raw = self._read_all().get(transfer_id)
            return TransferRecord.from_dict(raw) if raw else None

    def put(self, record: TransferRecord) -> None:
        with self._lock:
            data = self._read_all()
            data[record.transfer_id] = record.to_dict()
            self._path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=self._path.parent, prefix=".state-", suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(data, fh, ensure_ascii=False, indent=2)
                try:
                    os.chmod(tmp, 0o600)
                except OSError:  # pragma: no cover (e.g. Windows)
                    pass
                os.replace(tmp, self._path)
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
