"""Shared test helpers: path setup, settings factory and an in-memory fake provider."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from file_transfer_mcp.config import Settings  # noqa: E402
from file_transfer_mcp.errors import TransferError  # noqa: E402
from file_transfer_mcp.models import RemoteFile, ShareOutcome  # noqa: E402
from file_transfer_mcp.providers.base import TransferProvider  # noqa: E402
from file_transfer_mcp.service import TransferService  # noqa: E402
from file_transfer_mcp.state import StateStore  # noqa: E402


def make_settings(tmp: Path, **overrides) -> Settings:
    base = dict(
        provider="fake",
        state_file=tmp / "state" / "state.json",
        client_secrets_file=tmp / "client_secret.json",
        token_file=tmp / "token.json",
        allowed_roots=((tmp / "data").resolve(),),
        max_file_bytes=1024 * 1024,
        max_files_per_call=50,
        max_recipients=3,
        chunk_size=256 * 1024,
    )
    base.update(overrides)
    return Settings(**base)


class FakeProvider(TransferProvider):
    name = "fake"

    def __init__(self) -> None:
        self.folders: dict[str, tuple[str, str | None]] = {}  # id -> (name, parent_id)
        self.files: list[dict] = []
        self.share_calls: list[dict] = []
        self.fail_names: set[str] = set()
        self.fail_emails: set[str] = set()
        self._n = 0

    def _id(self, prefix: str) -> str:
        self._n += 1
        return f"{prefix}{self._n}"

    def create_container(self, name):
        fid = self._id("c")
        self.folders[fid] = (name, None)
        return fid, f"https://fake.example/folder/{fid}"

    def create_folder(self, name, parent_id):
        fid = self._id("d")
        self.folders[fid] = (name, parent_id)
        return fid

    def upload_file(self, local_path, parent_id, remote_name=None, progress=None):
        name = remote_name or local_path.name
        if name in self.fail_names:
            raise TransferError("provider_error", f"boom on {name}")
        size = local_path.stat().st_size
        if progress:
            progress(size // 2, size)
            progress(size, size)
        fid = self._id("f")
        self.files.append({"id": fid, "name": name, "parent": parent_id, "size": size,
                           "data": local_path.read_bytes()})
        return RemoteFile(fid, name, size, f"https://fake.example/file/{fid}")

    def share(self, container_id, emails, message):
        self.share_calls.append({"container": container_id, "emails": list(emails), "message": message})
        return [
            ShareOutcome(e, e not in self.fail_emails, None if e not in self.fail_emails else "rejected")
            for e in emails
        ]

    def get_link(self, container_id):
        return f"https://fake.example/folder/{container_id}"

    # helper: full remote path of a file (folder names joined by "/")
    def path_of(self, f: dict) -> str:
        parts = [f["name"]]
        pid = f["parent"]
        while pid is not None:
            name, parent = self.folders[pid]
            parts.append(name)
            pid = parent
        # drop the container name (top of chain)
        return "/".join(reversed(parts[:-1]))


class BaseCase(unittest.TestCase):
    """Creates tmp dirs, a data dir inside the allowed root, a fake provider and a service."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name).resolve()
        self.data = self.tmp / "data"
        self.data.mkdir()
        self.settings = make_settings(self.tmp)
        self.provider = FakeProvider()
        self.store = StateStore(self.settings.state_file)
        self.service = TransferService(self.provider, self.store, self.settings)

    def write(self, rel: str, content: str | bytes = "hello") -> Path:
        p = self.data / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, str):
            p.write_text(content, encoding="utf-8")
        else:
            p.write_bytes(content)
        return p
