"""Google Drive provider (Drive API v3).

A transfer is a Drive folder; "sending" means granting each recipient reader access to that
folder with a notification email (permissions.create with emailMessage). Scope used is
drive.file: the app only sees files it created itself.
"""

from __future__ import annotations

import logging
import mimetypes
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from ..config import Settings
from ..errors import TransferError
from ..models import RemoteFile, ShareOutcome
from .base import ByteProgress, TransferProvider

try:
    from googleapiclient.errors import HttpError
except ImportError:  # pragma: no cover - lets the module import without Google libs
    class HttpError(Exception):  # type: ignore[no-redef]
        pass

log = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/drive.file"]
FOLDER_MIME = "application/vnd.google-apps.folder"
RETRIES = 3
AUTH_HINT = (
    "Google Drive is not authorised (or the saved login expired). "
    "Run `python -m file_transfer_mcp.auth` once in a terminal, then try again."
)


def describe_http_error(exc: Exception) -> str:
    status = getattr(getattr(exc, "resp", None), "status", "?")
    reason = getattr(exc, "reason", None) or str(exc)
    return f"HTTP {status}: {reason}"


def load_credentials(settings: Settings):
    """Load saved OAuth credentials, refreshing them if needed. Never opens a browser."""
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
    except ImportError as exc:  # pragma: no cover
        raise TransferError(
            "missing_dependency", "Google client libraries are not installed (pip install -e .)."
        ) from exc

    token_file = settings.token_file
    if not token_file.exists():
        raise TransferError("auth_required", AUTH_HINT)
    creds = Credentials.from_authorized_user_file(str(token_file), SCOPES)
    if creds.valid:
        return creds
    if creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except Exception as exc:
            raise TransferError("auth_required", AUTH_HINT) from exc
        token_file.write_text(creds.to_json(), encoding="utf-8")
        return creds
    raise TransferError("auth_required", AUTH_HINT)


class DriveProvider(TransferProvider):
    name = "drive"

    def __init__(self, settings: Settings, service: Any | None = None) -> None:
        self._settings = settings
        self._service_obj = service  # injectable for tests
        self._lock = threading.RLock()  # googleapiclient services are not thread-safe

    # -- plumbing -----------------------------------------------------------------
    def _service(self):
        if self._service_obj is None:
            try:
                from googleapiclient.discovery import build
            except ImportError as exc:  # pragma: no cover
                raise TransferError(
                    "missing_dependency", "Google client libraries are not installed."
                ) from exc
            creds = load_credentials(self._settings)
            self._service_obj = build("drive", "v3", credentials=creds, cache_discovery=False)
        return self._service_obj

    @contextmanager
    def _guard(self):
        try:
            yield
        except TransferError:
            raise
        except HttpError as exc:
            raise TransferError(
                "provider_error", f"Google Drive error ({describe_http_error(exc)})"
            ) from exc
        except Exception as exc:
            if type(exc).__name__ == "RefreshError":
                raise TransferError("auth_required", AUTH_HINT) from exc
            raise

    def _execute(self, request):
        with self._lock, self._guard():
            return request.execute(num_retries=RETRIES)

    # -- TransferProvider ---------------------------------------------------------
    def create_container(self, name: str) -> tuple[str, str]:
        svc = self._service()
        meta = {"name": name, "mimeType": FOLDER_MIME}
        res = self._execute(svc.files().create(body=meta, fields="id,webViewLink"))
        return res["id"], res.get("webViewLink") or f"https://drive.google.com/drive/folders/{res['id']}"

    def create_folder(self, name: str, parent_id: str) -> str:
        svc = self._service()
        meta = {"name": name, "mimeType": FOLDER_MIME, "parents": [parent_id]}
        return self._execute(svc.files().create(body=meta, fields="id"))["id"]

    def upload_file(
        self,
        local_path: Path,
        parent_id: str,
        remote_name: str | None = None,
        progress: ByteProgress | None = None,
    ) -> RemoteFile:
        svc = self._service()
        name = remote_name or local_path.name
        size = local_path.stat().st_size
        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        try:
            from googleapiclient.http import MediaFileUpload
        except ImportError as exc:  # pragma: no cover
            raise TransferError("missing_dependency", "Google client libraries missing.") from exc

        # Resumable uploads are recommended for big files; empty files must use a plain upload.
        resumable = size > 0
        media = MediaFileUpload(
            str(local_path), mimetype=mime, chunksize=self._settings.chunk_size, resumable=resumable
        )
        try:
            request = svc.files().create(
                body={"name": name, "parents": [parent_id]},
                media_body=media,
                fields="id,name,size,webViewLink",
            )
            if not resumable:
                result = self._execute(request)
            else:
                result = None
                with self._lock, self._guard():
                    while result is None:
                        status, result = request.next_chunk(num_retries=RETRIES)
                        if status and progress:
                            progress(int(status.resumable_progress), size)
            if progress:
                progress(size, size)
        finally:
            fd = getattr(media, "_fd", None)  # avoid leaking the file handle
            if fd is not None:
                try:
                    fd.close()
                except Exception:  # pragma: no cover
                    pass
        return RemoteFile(
            remote_id=result["id"],
            name=result.get("name", name),
            size=int(result.get("size", size)),
            link=result.get("webViewLink"),
        )

    def share(self, container_id: str, emails: list[str], message: str) -> list[ShareOutcome]:
        svc = self._service()
        outcomes: list[ShareOutcome] = []
        # Sequential on purpose: Drive does not support concurrent permission changes on one file.
        for email in emails:
            kwargs: dict[str, Any] = {
                "fileId": container_id,
                "body": {"type": "user", "role": "reader", "emailAddress": email},
                "sendNotificationEmail": True,
                "fields": "id",
            }
            if message:
                kwargs["emailMessage"] = message
            try:
                self._execute(svc.permissions().create(**kwargs))
                outcomes.append(ShareOutcome(email=email, ok=True))
            except TransferError as exc:
                if exc.code == "auth_required":
                    raise
                log.warning("share failed for %s: %s", email, exc.message)
                outcomes.append(ShareOutcome(email=email, ok=False, error=exc.message))
        return outcomes

    def get_link(self, container_id: str) -> str:
        svc = self._service()
        res = self._execute(svc.files().get(fileId=container_id, fields="webViewLink"))
        return res.get("webViewLink") or f"https://drive.google.com/drive/folders/{container_id}"
