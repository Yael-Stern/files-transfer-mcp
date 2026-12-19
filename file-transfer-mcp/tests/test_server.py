"""Server-level tests: only run when the official `mcp` package is installed."""

import asyncio
import os
import tempfile
import unittest

try:
    import mcp  # noqa: F401
    HAVE_MCP = True
except ImportError:
    HAVE_MCP = False

import helpers  # noqa: F401  (sets sys.path)

EXPECTED = {"upload_file", "upload_multiple_files", "upload_folder",
            "send_transfer", "get_transfer_link", "get_transfer_status"}


@unittest.skipUnless(HAVE_MCP, "mcp package not installed")
class ServerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._old = {k: os.environ.get(k) for k in ("FTM_HOME", "FTM_ALLOWED_ROOTS")}
        os.environ["FTM_HOME"] = self._tmp.name
        os.environ["FTM_ALLOWED_ROOTS"] = self._tmp.name
        from file_transfer_mcp import server
        server.reset_service()
        self.server = server

    def tearDown(self):
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.server.reset_service()

    def test_all_six_tools_registered(self):
        tools = asyncio.run(self.server.mcp.list_tools())
        self.assertEqual({t.name for t in tools}, EXPECTED)

    def test_every_tool_has_a_description_and_schema(self):
        for t in asyncio.run(self.server.mcp.list_tools()):
            self.assertTrue(t.description and len(t.description) > 20, t.name)
            self.assertEqual(t.inputSchema.get("type"), "object", t.name)

    def test_error_becomes_structured_result_not_exception(self):
        result = asyncio.run(self.server.mcp.call_tool("get_transfer_status", {"transfer_id": "nope"}))
        self.assertIn("transfer_not_found", str(result))


if __name__ == "__main__":
    unittest.main()
