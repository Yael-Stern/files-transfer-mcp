from __future__ import annotations

from typing import Any


class TransferError(Exception):
    """An expected, user-presentable failure (bad input, auth, provider error...)."""

    def __init__(self, code: str, message: str, details: Any | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"ok": False, "error_code": self.code, "message": self.message}
        if self.details is not None:
            out["details"] = self.details
        return out
