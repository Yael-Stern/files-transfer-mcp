"""Input validation and local-filesystem safety checks."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from .config import Settings
from .errors import TransferError

# Pragmatic (not full RFC 5322) address check. Internationalised addresses are not supported.
EMAIL_RE = re.compile(
    r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@"
    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$"
)
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# Files that very likely contain secrets: never uploaded, even if asked.
SENSITIVE_NAMES = {
    ".env", ".netrc", "credentials.json", "token.json", "state.json",
    "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519",
}
SENSITIVE_SUFFIXES = {".pem", ".key", ".p12", ".pfx"}
SENSITIVE_PREFIXES = ("client_secret",)

# Skipped silently-but-reported when walking a folder.
JUNK_FILES = {".DS_Store", "Thumbs.db", "desktop.ini"}
SKIPPED_DIRS = {".git", "node_modules", "__pycache__"}


def clean_text(value: str | None, *, field_name: str, max_len: int) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise TransferError("invalid_input", f"{field_name} must be text")
    cleaned = _CTRL.sub("", value).strip()
    if len(cleaned) > max_len:
        raise TransferError(
            "invalid_input", f"{field_name} is too long ({len(cleaned)} > {max_len} characters)"
        )
    return cleaned


def validate_emails(raw: list[str] | str, max_recipients: int) -> list[str]:
    if isinstance(raw, str):
        items = [p for p in re.split(r"[,;\s]+", raw) if p]
    elif isinstance(raw, (list, tuple)):
        items = [str(p).strip() for p in raw if str(p).strip()]
    else:
        items = []
    if not items:
        raise TransferError("invalid_recipients", "At least one recipient email address is required.")

    invalid = [e for e in items if len(e) > 254 or not EMAIL_RE.match(e)]
    if invalid:
        raise TransferError(
            "invalid_recipients", "Some recipient addresses are not valid.", {"invalid": invalid}
        )

    seen: dict[str, None] = {}
    for e in items:
        seen.setdefault(e.lower(), None)
    emails = list(seen)
    if len(emails) > max_recipients:
        raise TransferError(
            "too_many_recipients",
            f"Too many recipients ({len(emails)}); the configured limit is {max_recipients}.",
        )
    return emails


def _within_roots(path: Path, roots: tuple[Path, ...]) -> bool:
    return any(path == root or path.is_relative_to(root) for root in roots)


def resolve_local_path(raw: str, settings: Settings, *, kind: str) -> Path:
    """Validate a user-supplied path. kind is 'file' or 'dir'. Returns the resolved path."""
    if not isinstance(raw, str) or not raw.strip():
        raise TransferError("invalid_path", "Path is empty.")
    p = Path(raw.strip().strip('"').strip("'")).expanduser()
    if not p.is_absolute():
        raise TransferError(
            "invalid_path", f"Path must be absolute (or start with ~): {raw!r}"
        )
    try:
        resolved = p.resolve(strict=True)
    except (OSError, RuntimeError):
        raise TransferError("path_not_found", f"Path does not exist: {raw}") from None

    if not _within_roots(resolved, settings.allowed_roots):
        allowed = ", ".join(str(r) for r in settings.allowed_roots)
        raise TransferError(
            "path_not_allowed",
            f"Path is outside the folders this server may read ({allowed}): {raw}",
        )
    if kind == "file" and not resolved.is_file():
        raise TransferError("not_a_file", f"Not a regular file: {raw}")
    if kind == "dir" and not resolved.is_dir():
        raise TransferError("not_a_directory", f"Not a directory: {raw}")
    if not os.access(resolved, os.R_OK):
        raise TransferError("not_readable", f"No read permission: {raw}")
    return resolved


def is_sensitive_name(name: str) -> bool:
    low = name.lower()
    return (
        low in SENSITIVE_NAMES
        or any(low.endswith(s) for s in SENSITIVE_SUFFIXES)
        or any(low.startswith(s) for s in SENSITIVE_PREFIXES)
    )


def file_problem(path: Path, settings: Settings) -> str | None:
    """Return a human-readable reason this file must not be uploaded, or None if OK."""
    if is_sensitive_name(path.name):
        return "looks like a credentials/secret file (blocked for safety; rename it if it is intended)"
    try:
        size = path.stat().st_size
    except OSError as exc:
        return f"cannot read file info ({exc})"
    if size > settings.max_file_bytes:
        mb = settings.max_file_bytes // (1024 * 1024)
        return f"file is larger than the configured limit of {mb} MB"
    if not os.access(path, os.R_OK):
        return "no read permission"
    return None


@dataclass
class FolderPlan:
    files: list[tuple[Path, str]] = field(default_factory=list)  # (absolute, posix rel path)
    dirs: list[str] = field(default_factory=list)  # posix rel paths, parents before children
    skipped: list[dict[str, str]] = field(default_factory=list)


def walk_folder(root: Path, settings: Settings) -> FolderPlan:
    """Plan an upload of a folder tree: no symlinks, no secrets, no junk, bounded size/count."""
    plan = FolderPlan()

    def on_error(exc: OSError) -> None:
        plan.skipped.append({"path": str(exc.filename), "reason": "unreadable directory"})

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False, onerror=on_error):
        dirnames.sort()
        filenames.sort()
        base = Path(dirpath)
        rel_dir = base.relative_to(root)

        kept: list[str] = []
        for d in dirnames:
            dp = base / d
            if dp.is_symlink():
                plan.skipped.append({"path": str(dp), "reason": "symbolic link"})
            elif d in SKIPPED_DIRS:
                plan.skipped.append({"path": str(dp), "reason": "excluded directory"})
            else:
                kept.append(d)
                plan.dirs.append((rel_dir / d).as_posix())
        dirnames[:] = kept

        for name in filenames:
            fp = base / name
            if fp.is_symlink():
                plan.skipped.append({"path": str(fp), "reason": "symbolic link"})
                continue
            if name in JUNK_FILES:
                plan.skipped.append({"path": str(fp), "reason": "system file"})
                continue
            if not fp.is_file():
                plan.skipped.append({"path": str(fp), "reason": "not a regular file"})
                continue
            problem = file_problem(fp, settings)
            if problem:
                plan.skipped.append({"path": str(fp), "reason": problem})
                continue
            plan.files.append((fp, (rel_dir / name).as_posix()))
            if len(plan.files) > settings.max_files_per_call:
                raise TransferError(
                    "too_many_files",
                    f"The folder has more than {settings.max_files_per_call} files. "
                    "Upload a smaller folder, or raise FTM_MAX_FILES.",
                )
    return plan
