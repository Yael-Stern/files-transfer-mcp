"""Runtime settings, read from environment variables (optionally a .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

try:  # python-dotenv is optional at import time
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass

DEFAULT_HOME = Path.home() / ".file_transfer_mcp"


def _int_env(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ValueError(f"Environment variable {name} must be an integer, got {raw!r}") from None
    if value <= 0:
        raise ValueError(f"Environment variable {name} must be positive, got {value}")
    return value


@dataclass(frozen=True)
class Settings:
    provider: str
    state_file: Path
    client_secrets_file: Path
    token_file: Path
    allowed_roots: tuple[Path, ...]
    max_file_bytes: int
    max_files_per_call: int
    max_recipients: int
    chunk_size: int  # bytes; must be a multiple of 256 KiB for Drive resumable uploads


def load_settings() -> Settings:
    base = Path(os.environ.get("FTM_HOME") or DEFAULT_HOME).expanduser()

    roots_raw = os.environ.get("FTM_ALLOWED_ROOTS", "")
    roots = tuple(
        Path(p).expanduser().resolve() for p in roots_raw.split(os.pathsep) if p.strip()
    )
    if not roots:
        roots = (Path.home().resolve(),)

    return Settings(
        provider=(os.environ.get("FTM_PROVIDER") or "drive").strip().lower(),
        state_file=base / "state.json",
        client_secrets_file=Path(
            os.environ.get("GOOGLE_OAUTH_CLIENT_FILE") or base / "client_secret.json"
        ).expanduser(),
        token_file=Path(os.environ.get("GOOGLE_TOKEN_FILE") or base / "token.json").expanduser(),
        allowed_roots=roots,
        max_file_bytes=_int_env("FTM_MAX_FILE_MB", 2048) * 1024 * 1024,
        max_files_per_call=_int_env("FTM_MAX_FILES", 500),
        max_recipients=_int_env("FTM_MAX_RECIPIENTS", 10),
        chunk_size=_int_env("FTM_CHUNK_MB", 8) * 1024 * 1024,  # whole MiB => multiple of 256 KiB
    )
