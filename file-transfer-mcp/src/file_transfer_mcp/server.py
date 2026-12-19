"""MCP server entry point (stdio). IMPORTANT: never print to stdout here - stdout carries the
MCP protocol. All logging goes to stderr."""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import threading
from typing import Any, Callable

from mcp.server.fastmcp import Context, FastMCP

from .config import load_settings
from .errors import TransferError
from .providers import get_provider
from .service import TransferService
from .state import StateStore

logging.basicConfig(
    level=os.environ.get("FTM_LOG_LEVEL", "INFO").upper(),
    stream=sys.stderr,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("file_transfer_mcp")

INSTRUCTIONS = """\
Uploads local files/folders to a cloud provider and shares them with recipients by email.
Typical flow: upload_file / upload_multiple_files / upload_folder (they return a transfer_id;
pass the same transfer_id to add more items to the same transfer) -> send_transfer WITHOUT a
confirmation_token to get a preview -> show the preview to the user and ask for explicit approval
-> send_transfer again with the same arguments plus the confirmation_token.
NEVER send without the user's explicit approval of the previewed recipients and text.
Paths must be absolute (or start with ~). Tools return {"ok": false, "error_code", "message"}
on failure; relay the message to the user.
"""

mcp = FastMCP("file-transfer", instructions=INSTRUCTIONS)

_service: TransferService | None = None
_service_lock = threading.Lock()


def get_service() -> TransferService:
    """Build the service lazily so the server can start (and list tools) without credentials."""
    global _service
    with _service_lock:
        if _service is None:
            settings = load_settings()
            _service = TransferService(
                get_provider(settings), StateStore(settings.state_file), settings
            )
        return _service


def reset_service() -> None:  # used by tests
    global _service
    with _service_lock:
        _service = None


async def _report(ctx: Context, done: float, total: float, message: str) -> None:
    try:
        try:
            await ctx.report_progress(done, total, message)
        except TypeError:  # older SDKs have no `message` argument
            await ctx.report_progress(done, total)
    except Exception:  # progress is best-effort only
        pass


async def _run(func: Callable[..., dict[str, Any]], ctx: Context | None = None, **kwargs: Any) -> dict[str, Any]:
    """Run blocking service code in a worker thread and convert errors into tool results."""
    loop = asyncio.get_running_loop()
    if ctx is not None:
        def progress(done: float, total: float, message: str) -> None:
            asyncio.run_coroutine_threadsafe(_report(ctx, done, total, message), loop)

        kwargs["progress"] = progress
    try:
        return await asyncio.to_thread(func, **kwargs)
    except TransferError as exc:
        return exc.to_dict()
    except Exception as exc:
        log.exception("unexpected error in tool")
        return {
            "ok": False,
            "error_code": "internal_error",
            "message": f"Unexpected error: {type(exc).__name__}: {exc}",
        }


async def _with_service(method: str, ctx: Context | None = None, **kwargs: Any) -> dict[str, Any]:
    try:
        func = getattr(get_service(), method)
    except TransferError as exc:
        return exc.to_dict()
    return await _run(func, ctx, **kwargs)


@mcp.tool()
async def upload_file(
    path: str,
    ctx: Context,
    transfer_id: str | None = None,
    transfer_name: str | None = None,
) -> dict[str, Any]:
    """Upload ONE local file (original file name is kept) and add it to a transfer.

    Does not send anything to anyone. Returns a transfer_id.

    Args:
        path: Absolute path of the file (or starting with ~).
        transfer_id: Add the file to this existing, not-yet-sent transfer. Omit to start a new one.
        transfer_name: Optional title for a NEW transfer.
    """
    return await _with_service(
        "upload_files", ctx, paths=[path], transfer_id=transfer_id, transfer_name=transfer_name
    )


@mcp.tool()
async def upload_multiple_files(
    paths: list[str],
    ctx: Context,
    transfer_id: str | None = None,
    transfer_name: str | None = None,
) -> dict[str, Any]:
    """Upload several local files into ONE transfer. All paths are validated first; if any is
    invalid nothing is uploaded. Does not send anything to anyone.

    Args:
        paths: Absolute paths of the files.
        transfer_id: Add to this existing, not-yet-sent transfer. Omit to start a new one.
        transfer_name: Optional title for a NEW transfer.
    """
    return await _with_service(
        "upload_files", ctx, paths=paths, transfer_id=transfer_id, transfer_name=transfer_name
    )


@mcp.tool()
async def upload_folder(
    folder_path: str,
    ctx: Context,
    transfer_id: str | None = None,
    transfer_name: str | None = None,
) -> dict[str, Any]:
    """Upload a whole local folder, keeping its sub-folder structure. Symbolic links, secret-looking
    files (.env, keys, credentials), .git, node_modules and system junk are skipped and reported.
    To upload several folders, call this repeatedly with the same transfer_id.
    Does not send anything to anyone.

    Args:
        folder_path: Absolute path of the folder (or starting with ~).
        transfer_id: Add to this existing, not-yet-sent transfer. Omit to start a new one.
        transfer_name: Optional title for a NEW transfer.
    """
    return await _with_service(
        "upload_folder", ctx, folder_path=folder_path, transfer_id=transfer_id,
        transfer_name=transfer_name,
    )


@mcp.tool()
async def send_transfer(
    transfer_id: str,
    recipients: list[str],
    subject: str = "",
    message: str = "",
    confirmation_token: str | None = None,
) -> dict[str, Any]:
    """Share a transfer with recipients by email. TWO STEPS, to protect the user:

    1) Call WITHOUT confirmation_token: nothing is sent; you get a preview and a confirmation_token.
       Show the preview to the user and ask for explicit approval.
    2) Only after the user approves, call again with the SAME transfer_id, recipients, subject and
       message, plus the confirmation_token.

    With the Google Drive provider the subject becomes the first line of the personal message
    (Drive emails have no separate subject line).

    Args:
        transfer_id: The id returned by an upload tool.
        recipients: Recipient email addresses.
        subject: Optional subject / headline.
        message: Optional personal message.
        confirmation_token: Token from the preview step. Omit on the first call.
    """
    return await _with_service(
        "send_transfer", None, transfer_id=transfer_id, recipients=recipients, subject=subject,
        message=message, confirmation_token=confirmation_token,
    )


@mcp.tool()
async def get_transfer_link(transfer_id: str) -> dict[str, Any]:
    """Get the link of a transfer, plus who currently has access to it.

    Args:
        transfer_id: The id returned by an upload tool.
    """
    return await _with_service("get_transfer_link", None, transfer_id=transfer_id)


@mcp.tool()
async def get_transfer_status(transfer_id: str) -> dict[str, Any]:
    """Show the status of a transfer: upload state, files, size, who it was sent to, and errors.

    Args:
        transfer_id: The id returned by an upload tool.
    """
    return await _with_service("get_transfer_status", None, transfer_id=transfer_id)


def main() -> None:
    mcp.run()  # stdio transport


if __name__ == "__main__":
    main()
