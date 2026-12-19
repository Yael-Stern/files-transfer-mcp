"""Business logic. Pure Python: depends only on the provider interface, so it is easy to test."""

from __future__ import annotations

import hashlib
import json
import logging
import posixpath
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any, Callable

from .config import Settings
from .errors import TransferError
from .models import TransferRecord, format_size
from .providers.base import TransferProvider
from .state import StateStore
from .validation import (
    clean_text,
    file_problem,
    resolve_local_path,
    validate_emails,
    walk_folder,
)

log = logging.getLogger(__name__)

# progress(done, total, message) - done/total are floats in "files" units
ProgressFn = Callable[[float, float, str], None]

STATUS_TEXT = {
    "draft": "Transfer created, nothing uploaded yet.",
    "ready": "Files uploaded. Not sent to anyone yet.",
    "sent": "Sent: all requested recipients were given access.",
    "partially_sent": "Partially sent: some recipients could not be given access (see share_failures).",
}


@dataclass
class _Item:
    source: Path
    rel_path: str  # posix path inside the transfer, e.g. "Documents/a/b.txt"


class TransferService:
    def __init__(self, provider: TransferProvider, store: StateStore, settings: Settings) -> None:
        self.provider = provider
        self.store = store
        self.settings = settings

    # ------------------------------------------------------------------ uploads
    def upload_files(
        self,
        paths: list[str],
        transfer_id: str | None = None,
        transfer_name: str | None = None,
        progress: ProgressFn | None = None,
    ) -> dict[str, Any]:
        if not isinstance(paths, (list, tuple)) or not paths:
            raise TransferError("invalid_input", "Provide at least one file path.")
        if len(paths) > self.settings.max_files_per_call:
            raise TransferError(
                "too_many_files", f"At most {self.settings.max_files_per_call} files per call."
            )

        # Validate everything first: either the whole request is acceptable or nothing happens.
        resolved: list[Path] = []
        problems: list[dict[str, str]] = []
        for raw in paths:
            try:
                p = resolve_local_path(raw, self.settings, kind="file")
            except TransferError as exc:
                problems.append({"path": str(raw), "problem": exc.message})
                continue
            reason = file_problem(p, self.settings)
            if reason:
                problems.append({"path": str(raw), "problem": reason})
            elif p not in resolved:
                resolved.append(p)
        if problems:
            raise TransferError(
                "invalid_input", "Some files cannot be uploaded; nothing was uploaded.", problems
            )

        record = self._open_transfer(transfer_id, transfer_name)
        items = [
            _Item(src, self._claim_top_name(record, src.name, str(src), is_dir=False))
            for src in resolved
        ]
        return self._run_uploads(record, [], items, skipped=[], progress=progress)

    def upload_folder(
        self,
        folder_path: str,
        transfer_id: str | None = None,
        transfer_name: str | None = None,
        progress: ProgressFn | None = None,
    ) -> dict[str, Any]:
        root = resolve_local_path(folder_path, self.settings, kind="dir")
        plan = walk_folder(root, self.settings)  # raises on too many files

        record = self._open_transfer(transfer_id, transfer_name)
        top = self._claim_top_name(record, root.name or "folder", str(root), is_dir=True)
        dirs = [top] + [f"{top}/{d}" for d in plan.dirs]
        items = [_Item(fp, f"{top}/{rel}") for fp, rel in plan.files]
        return self._run_uploads(record, dirs, items, skipped=plan.skipped, progress=progress)

    # ------------------------------------------------------------------ send
    def send_transfer(
        self,
        transfer_id: str,
        recipients: list[str] | str,
        subject: str = "",
        message: str = "",
        confirmation_token: str | None = None,
    ) -> dict[str, Any]:
        record = self._require(transfer_id)
        if not record.files:
            raise TransferError("nothing_to_send", "This transfer has no uploaded files yet.")
        emails = validate_emails(recipients, self.settings.max_recipients)
        subject = clean_text(subject, field_name="subject", max_len=200)
        message = clean_text(message, field_name="message", max_len=4000)

        already = {s["email"] for s in record.shares if s.get("ok")}
        new = [e for e in emails if e not in already]
        if not new:
            raise TransferError(
                "already_sent", "All of these recipients already have access to this transfer."
            )

        token = self._make_token(record, emails, subject, message)

        if confirmation_token is None:
            record.pending_token = token
            record.touch()
            self.store.put(record)
            return {
                "ok": True,
                "status": "awaiting_confirmation",
                "transfer_id": record.transfer_id,
                "preview": {
                    "provider": record.provider,
                    "files": len(record.files),
                    "total_size": format_size(record.total_bytes),
                    "top_level_items": sorted(record.roots)[:20],
                    "recipients": new,
                    "already_had_access": sorted(already & set(emails)),
                    "subject": subject,
                    "message": message,
                    "delivery": (
                        "Each recipient gets a Google Drive sharing email and must open the link "
                        "with the Google account of the address given."
                        if record.provider == "drive"
                        else "Recipients are notified by the provider."
                    ),
                },
                "confirmation_token": token,
                "assistant_instructions": (
                    "NOT SENT YET. Show this preview to the user and ask for explicit approval. "
                    "Only after the user clearly approves, call send_transfer again with exactly "
                    "the same transfer_id, recipients, subject, message and this confirmation_token."
                ),
            }

        if confirmation_token != token or record.pending_token != token:
            raise TransferError(
                "confirmation_mismatch",
                "The confirmation does not match the previewed request (recipients, text or "
                "files changed). Call send_transfer without a token to get a fresh preview.",
            )

        text = f"{subject}\n\n{message}" if subject and message else (subject or message)
        outcomes = self.provider.share(record.container_id, new, text)
        for o in outcomes:
            record.shares.append({"email": o.email, "ok": o.ok, "error": o.error})
        record.pending_token = None

        ok_now = [o.email for o in outcomes if o.ok]
        failed_now = [{"email": o.email, "error": o.error} for o in outcomes if not o.ok]
        if ok_now and not failed_now:
            record.status = "sent"
        elif ok_now:
            record.status = "partially_sent"
        record.last_error = (
            "; ".join(f"{f['email']}: {f['error']}" for f in failed_now) if failed_now else None
        )
        record.touch()
        self.store.put(record)

        result: dict[str, Any] = {
            "ok": not failed_now,
            "status": record.status,
            "transfer_id": record.transfer_id,
            "shared_with": ok_now,
            "failed": failed_now,
            "link": record.container_link,
        }
        if failed_now:
            result["message"] = (
                "Some recipients could not be given access. Check the addresses (Google Drive "
                "needs an address that can sign in with a Google account) and retry for them."
            )
        return result

    # ------------------------------------------------------------------ link & status
    def get_transfer_link(self, transfer_id: str) -> dict[str, Any]:
        record = self._require(transfer_id)
        link = self.provider.get_link(record.container_id) or record.container_link
        shared = [s["email"] for s in record.shares if s.get("ok")]
        return {
            "ok": True,
            "transfer_id": record.transfer_id,
            "link": link,
            "shared_with": shared,
            "access": (
                "Only the listed recipients (and you) can open this link."
                if shared
                else "Not shared with anyone yet: only you can open this link."
            ),
        }

    def get_transfer_status(self, transfer_id: str) -> dict[str, Any]:
        record = self._require(transfer_id)
        names = [f["rel_path"] for f in record.files]
        return {
            "ok": True,
            "transfer_id": record.transfer_id,
            "name": record.name,
            "provider": record.provider,
            "status": record.status,
            "status_explained": STATUS_TEXT.get(record.status, record.status),
            "created_at": record.created_at,
            "updated_at": record.updated_at,
            "files_count": len(record.files),
            "total_bytes": record.total_bytes,
            "total_size": format_size(record.total_bytes),
            "files": names[:50],
            "files_truncated": len(names) > 50,
            "link": record.container_link,
            "shared_with": [s["email"] for s in record.shares if s.get("ok")],
            "share_failures": [
                {"email": s["email"], "error": s.get("error")}
                for s in record.shares
                if not s.get("ok")
            ],
            "last_error": record.last_error,
        }

    # ------------------------------------------------------------------ internals
    def _require(self, transfer_id: str) -> TransferRecord:
        tid = (transfer_id or "").strip()
        record = self.store.get(tid) if tid else None
        if record is None:
            raise TransferError("transfer_not_found", f"No transfer with id {transfer_id!r}.")
        return record

    def _open_transfer(self, transfer_id: str | None, name: str | None) -> TransferRecord:
        if transfer_id:
            record = self._require(transfer_id)
            if record.status in ("sent", "partially_sent"):
                raise TransferError(
                    "transfer_already_sent",
                    "This transfer was already sent and can't be modified. "
                    "Omit transfer_id to start a new transfer.",
                )
            return record

        tid = uuid.uuid4().hex[:12]
        title = clean_text(name, field_name="transfer_name", max_len=100) or (
            f"Transfer {datetime.now():%Y-%m-%d %H:%M} ({tid[:6]})"
        )
        container_id, link = self.provider.create_container(title)
        record = TransferRecord(
            transfer_id=tid,
            name=title,
            provider=self.provider.name,
            container_id=container_id,
            container_link=link,
        )
        record.folders[""] = container_id
        self.store.put(record)
        return record

    @staticmethod
    def _claim_top_name(record: TransferRecord, name: str, source: str, *, is_dir: bool) -> str:
        """Pick the top-level name for a file/folder, de-duplicating clashes from other sources."""
        pp = PurePosixPath(name)
        n = 1
        while True:
            if n == 1:
                cand = name
            elif is_dir:
                cand = f"{name} ({n})"
            else:
                cand = f"{pp.stem} ({n}){pp.suffix}"
            owner = record.roots.get(cand)
            if owner is None or owner == source:
                record.roots[cand] = source
                return cand
            n += 1

    def _ensure_folders(self, record: TransferRecord, dirs: list[str]) -> None:
        for rel in sorted(dirs, key=lambda d: (d.count("/"), d)):
            if rel in record.folders:
                continue
            parent_id = record.folders[posixpath.dirname(rel)]
            record.folders[rel] = self.provider.create_folder(posixpath.basename(rel), parent_id)
            self.store.put(record)

    def _run_uploads(
        self,
        record: TransferRecord,
        dirs: list[str],
        items: list[_Item],
        skipped: list[dict[str, str]],
        progress: ProgressFn | None,
    ) -> dict[str, Any]:
        notify: ProgressFn = progress or (lambda *_: None)

        done_keys = {(f["rel_path"], f["source"], f["size"]) for f in record.files}
        pending: list[_Item] = []
        already: list[str] = []
        for it in items:
            if (it.rel_path, str(it.source), it.source.stat().st_size) in done_keys:
                already.append(it.rel_path)
            else:
                pending.append(it)

        try:
            self._ensure_folders(record, dirs)
        except TransferError:
            self.store.put(record)
            raise

        uploaded: list[dict[str, Any]] = []
        failed: list[dict[str, str]] = []
        total = len(pending)
        for i, it in enumerate(pending):
            parent_id = record.folders[posixpath.dirname(it.rel_path)]

            def on_bytes(sent: int, size: int, _i: int = i, _rel: str = it.rel_path) -> None:
                notify(_i + (sent / size if size else 1.0), total, f"Uploading {_rel}")

            try:
                remote = self.provider.upload_file(
                    it.source, parent_id, remote_name=posixpath.basename(it.rel_path),
                    progress=on_bytes,
                )
            except TransferError as exc:
                if exc.code == "auth_required":
                    self.store.put(record)
                    raise
                failed.append({"path": str(it.source), "rel_path": it.rel_path, "error": exc.message})
                continue
            except Exception as exc:  # network errors, I/O errors... keep going with other files
                log.exception("upload failed for %s", it.source)
                failed.append(
                    {"path": str(it.source), "rel_path": it.rel_path,
                     "error": f"{type(exc).__name__}: {exc}"}
                )
                continue

            entry = {
                "rel_path": it.rel_path,
                "source": str(it.source),
                "size": remote.size,
                "remote_id": remote.remote_id,
                "link": remote.link,
            }
            record.files.append(entry)
            uploaded.append({"rel_path": it.rel_path, "size": remote.size})
            record.touch()
            self.store.put(record)  # persist after every file so a crash loses nothing
            notify(i + 1, total, f"Uploaded {it.rel_path}")

        if record.files and record.status == "draft":
            record.status = "ready"
        record.last_error = (
            f"{len(failed)} file(s) failed to upload: " + "; ".join(f["rel_path"] for f in failed)
            if failed
            else None
        )
        record.touch()
        self.store.put(record)

        result: dict[str, Any] = {
            "ok": not failed,
            "transfer_id": record.transfer_id,
            "status": record.status,
            "uploaded": uploaded,
            "already_uploaded": already,
            "failed": failed,
            "skipped": skipped,
            "totals": {"files": len(record.files), "size": format_size(record.total_bytes)},
            "next_step": (
                "Upload more with the same transfer_id, or call send_transfer to preview and send."
            ),
        }
        if failed:
            result["message"] = (
                "Some files failed. Calling the same upload again with this transfer_id retries "
                "only the missing files."
            )
        return result

    @staticmethod
    def _make_token(record: TransferRecord, emails: list[str], subject: str, message: str) -> str:
        payload = json.dumps(
            {
                "t": record.transfer_id,
                "e": sorted(emails),
                "s": subject,
                "m": message,
                "n": len(record.files),
                "b": record.total_bytes,
            },
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
