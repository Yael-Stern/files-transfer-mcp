from __future__ import annotations

from ..config import Settings
from ..errors import TransferError
from .base import TransferProvider


def get_provider(settings: Settings) -> TransferProvider:
    if settings.provider == "drive":
        from .drive import DriveProvider

        return DriveProvider(settings)
    if settings.provider == "jumbomail":
        from .jumbomail import JumboMailProvider

        return JumboMailProvider()
    raise TransferError(
        "unknown_provider", f"Unknown FTM_PROVIDER {settings.provider!r} (use 'drive')."
    )
