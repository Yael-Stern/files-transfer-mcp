import os
import unittest

from helpers import BaseCase, make_settings
from file_transfer_mcp.errors import TransferError
from file_transfer_mcp.validation import (
    clean_text, file_problem, resolve_local_path, validate_emails, walk_folder,
)


class EmailTests(unittest.TestCase):
    def test_ok_dedupes_and_lowercases(self):
        self.assertEqual(
            validate_emails(["A@Example.com", "a@example.com", " b@x.org "], 5),
            ["a@example.com", "b@x.org"],
        )

    def test_accepts_comma_separated_string(self):
        self.assertEqual(validate_emails("a@x.com, b@y.com; c@z.com", 5), ["a@x.com", "b@y.com", "c@z.com"])

    def test_rejects_invalid(self):
        with self.assertRaises(TransferError) as cm:
            validate_emails(["good@x.com", "not-an-email", "a@b"], 5)
        self.assertEqual(cm.exception.code, "invalid_recipients")
        self.assertEqual(cm.exception.details["invalid"], ["not-an-email", "a@b"])

    def test_rejects_empty(self):
        with self.assertRaises(TransferError):
            validate_emails([], 5)

    def test_limit(self):
        with self.assertRaises(TransferError) as cm:
            validate_emails(["a@x.com", "b@x.com", "c@x.com"], 2)
        self.assertEqual(cm.exception.code, "too_many_recipients")


class TextTests(unittest.TestCase):
    def test_clean_text(self):
        self.assertEqual(clean_text("  hi\x00 there \n", field_name="m", max_len=50), "hi there")
        self.assertEqual(clean_text(None, field_name="m", max_len=5), "")
        with self.assertRaises(TransferError):
            clean_text("x" * 10, field_name="m", max_len=5)


class PathTests(BaseCase):
    def test_valid_file(self):
        p = self.write("a.txt")
        self.assertEqual(resolve_local_path(str(p), self.settings, kind="file"), p)

    def test_outside_allowed_roots(self):
        outside = self.tmp / "outside.txt"
        outside.write_text("x")
        with self.assertRaises(TransferError) as cm:
            resolve_local_path(str(outside), self.settings, kind="file")
        self.assertEqual(cm.exception.code, "path_not_allowed")

    def test_dotdot_escape_is_resolved_and_rejected(self):
        (self.tmp / "secret.txt").write_text("x")
        sneaky = str(self.data / ".." / "secret.txt")
        with self.assertRaises(TransferError) as cm:
            resolve_local_path(sneaky, self.settings, kind="file")
        self.assertEqual(cm.exception.code, "path_not_allowed")

    def test_symlink_escape_rejected(self):
        target = self.tmp / "secret.txt"
        target.write_text("x")
        link = self.data / "link.txt"
        try:
            os.symlink(target, link)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unsupported")
        with self.assertRaises(TransferError) as cm:
            resolve_local_path(str(link), self.settings, kind="file")
        self.assertEqual(cm.exception.code, "path_not_allowed")

    def test_relative_path_rejected(self):
        with self.assertRaises(TransferError) as cm:
            resolve_local_path("report.pdf", self.settings, kind="file")
        self.assertEqual(cm.exception.code, "invalid_path")

    def test_missing(self):
        with self.assertRaises(TransferError) as cm:
            resolve_local_path(str(self.data / "nope.txt"), self.settings, kind="file")
        self.assertEqual(cm.exception.code, "path_not_found")

    def test_kind_mismatch(self):
        p = self.write("a.txt")
        with self.assertRaises(TransferError) as cm:
            resolve_local_path(str(p), self.settings, kind="dir")
        self.assertEqual(cm.exception.code, "not_a_directory")
        with self.assertRaises(TransferError) as cm:
            resolve_local_path(str(self.data), self.settings, kind="file")
        self.assertEqual(cm.exception.code, "not_a_file")


class FileProblemTests(BaseCase):
    def test_sensitive_names_blocked(self):
        for name in (".env", "id_rsa", "server.pem", "client_secret_123.json", "token.json"):
            p = self.write(name)
            self.assertIsNotNone(file_problem(p, self.settings), name)

    def test_normal_file_ok(self):
        self.assertIsNone(file_problem(self.write("report.pdf"), self.settings))

    def test_too_large(self):
        s = make_settings(self.tmp, max_file_bytes=10)
        p = self.write("big.bin", b"x" * 11)
        self.assertIn("larger", file_problem(p, s))


class WalkFolderTests(BaseCase):
    def test_structure_and_skips(self):
        self.write("proj/a.txt")
        self.write("proj/sub/b.txt")
        self.write("proj/sub/deep/c.txt")
        (self.data / "proj" / "empty").mkdir()
        self.write("proj/.DS_Store")
        self.write("proj/.env", "SECRET=1")
        self.write("proj/.git/config")
        self.write("proj/node_modules/x/index.js")
        plan = walk_folder(self.data / "proj", self.settings)

        self.assertEqual([r for _, r in plan.files], ["a.txt", "sub/b.txt", "sub/deep/c.txt"])
        self.assertEqual(plan.dirs, ["empty", "sub", "sub/deep"])
        reasons = {s["path"].split("proj")[-1].strip("/\\"): s["reason"] for s in plan.skipped}
        self.assertIn(".DS_Store", reasons)
        self.assertIn(".env", reasons)
        self.assertIn(".git", reasons)
        self.assertIn("node_modules", reasons)

    def test_symlink_skipped(self):
        real = self.write("proj/real.txt")
        try:
            os.symlink(real, self.data / "proj" / "link.txt")
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unsupported")
        plan = walk_folder(self.data / "proj", self.settings)
        self.assertEqual([r for _, r in plan.files], ["real.txt"])
        self.assertTrue(any(s["reason"] == "symbolic link" for s in plan.skipped))

    def test_too_many_files(self):
        s = make_settings(self.tmp, max_files_per_call=2)
        for i in range(3):
            self.write(f"proj/f{i}.txt")
        with self.assertRaises(TransferError) as cm:
            walk_folder(self.data / "proj", s)
        self.assertEqual(cm.exception.code, "too_many_files")


if __name__ == "__main__":
    unittest.main()
