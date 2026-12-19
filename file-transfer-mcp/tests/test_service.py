import unittest

from helpers import BaseCase, make_settings
from file_transfer_mcp.errors import TransferError
from file_transfer_mcp.service import TransferService
from file_transfer_mcp.state import StateStore


class UploadFileTests(BaseCase):
    def test_single_file_creates_transfer(self):
        p = self.write("report.pdf", "PDFDATA")
        res = self.service.upload_files([str(p)])
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "ready")
        self.assertEqual(res["uploaded"], [{"rel_path": "report.pdf", "size": 7}])
        self.assertEqual(len(self.provider.files), 1)
        self.assertEqual(self.provider.files[0]["name"], "report.pdf")  # original name kept
        self.assertEqual(self.provider.files[0]["data"], b"PDFDATA")

    def test_multiple_files_one_transfer(self):
        a, b, c = self.write("a.txt"), self.write("b.txt"), self.write("c.txt")
        res = self.service.upload_files([str(a), str(b), str(c)], transfer_name="Mine")
        self.assertEqual(res["totals"]["files"], 3)
        self.assertEqual(len(self.provider.folders), 1)  # exactly one container
        self.assertEqual(self.provider.folders[next(iter(self.provider.folders))][0], "Mine")

    def test_add_to_existing_transfer(self):
        r1 = self.service.upload_files([str(self.write("a.txt"))])
        r2 = self.service.upload_files([str(self.write("b.txt"))], transfer_id=r1["transfer_id"])
        self.assertEqual(r2["transfer_id"], r1["transfer_id"])
        self.assertEqual(r2["totals"]["files"], 2)

    def test_any_invalid_path_aborts_everything(self):
        good = self.write("a.txt")
        with self.assertRaises(TransferError) as cm:
            self.service.upload_files([str(good), str(self.data / "missing.txt")])
        self.assertEqual(cm.exception.code, "invalid_input")
        self.assertEqual(len(cm.exception.details), 1)
        self.assertEqual(self.provider.files, [])
        self.assertEqual(self.provider.folders, {})  # no container created either

    def test_sensitive_file_rejected(self):
        with self.assertRaises(TransferError):
            self.service.upload_files([str(self.write(".env", "KEY=1"))])
        self.assertEqual(self.provider.files, [])

    def test_empty_list_rejected(self):
        with self.assertRaises(TransferError):
            self.service.upload_files([])

    def test_same_name_from_different_dirs_is_renamed(self):
        a = self.write("one/report.pdf", "1")
        b = self.write("two/report.pdf", "2")
        res = self.service.upload_files([str(a), str(b)])
        names = sorted(f["name"] for f in self.provider.files)
        self.assertEqual(names, ["report (2).pdf", "report.pdf"])
        self.assertTrue(res["ok"])

    def test_duplicate_path_in_one_call_uploaded_once(self):
        a = self.write("a.txt")
        self.service.upload_files([str(a), str(a)])
        self.assertEqual(len(self.provider.files), 1)

    def test_partial_failure_continues_and_retry_only_uploads_missing(self):
        a, b, c = self.write("a.txt"), self.write("b.txt"), self.write("c.txt")
        self.provider.fail_names = {"b.txt"}
        res = self.service.upload_files([str(a), str(b), str(c)])
        self.assertFalse(res["ok"])
        self.assertEqual([f["rel_path"] for f in res["failed"]], ["b.txt"])
        self.assertEqual(sorted(u["rel_path"] for u in res["uploaded"]), ["a.txt", "c.txt"])
        self.assertEqual(res["status"], "ready")

        self.provider.fail_names = set()
        again = self.service.upload_files([str(a), str(b), str(c)], transfer_id=res["transfer_id"])
        self.assertTrue(again["ok"])
        self.assertEqual([u["rel_path"] for u in again["uploaded"]], ["b.txt"])
        self.assertEqual(sorted(again["already_uploaded"]), ["a.txt", "c.txt"])
        self.assertEqual(len(self.provider.files), 3)

    def test_progress_callback(self):
        calls = []
        self.service.upload_files([str(self.write("a.txt", "abcd"))],
                                  progress=lambda d, t, m: calls.append((d, t, m)))
        self.assertTrue(calls)
        self.assertEqual(calls[-1][0], 1)
        self.assertEqual(calls[-1][1], 1)

    def test_unknown_transfer_id(self):
        with self.assertRaises(TransferError) as cm:
            self.service.upload_files([str(self.write("a.txt"))], transfer_id="nope")
        self.assertEqual(cm.exception.code, "transfer_not_found")


class UploadFolderTests(BaseCase):
    def test_structure_preserved(self):
        self.write("Documents/a.txt")
        self.write("Documents/sub/b.txt")
        self.write("Documents/sub/deep/c.txt")
        (self.data / "Documents" / "empty").mkdir()
        res = self.service.upload_folder(str(self.data / "Documents"))
        self.assertTrue(res["ok"])
        paths = sorted(self.provider.path_of(f) for f in self.provider.files)
        self.assertEqual(paths, ["Documents/a.txt", "Documents/sub/b.txt", "Documents/sub/deep/c.txt"])
        folder_names = sorted(n for n, parent in self.provider.folders.values() if parent)
        self.assertEqual(folder_names, ["Documents", "deep", "empty", "sub"])

    def test_skips_reported(self):
        self.write("D/a.txt")
        self.write("D/.env", "X=1")
        res = self.service.upload_folder(str(self.data / "D"))
        self.assertEqual(len(self.provider.files), 1)
        self.assertEqual(len(res["skipped"]), 1)

    def test_multiple_folders_into_one_transfer(self):
        self.write("One/a.txt")
        self.write("Two/b.txt")
        r1 = self.service.upload_folder(str(self.data / "One"))
        r2 = self.service.upload_folder(str(self.data / "Two"), transfer_id=r1["transfer_id"])
        self.assertEqual(r2["totals"]["files"], 2)
        paths = sorted(self.provider.path_of(f) for f in self.provider.files)
        self.assertEqual(paths, ["One/a.txt", "Two/b.txt"])

    def test_retry_does_not_duplicate_files(self):
        self.write("D/a.txt")
        self.write("D/b.txt")
        self.provider.fail_names = {"b.txt"}
        r1 = self.service.upload_folder(str(self.data / "D"))
        self.assertFalse(r1["ok"])
        self.provider.fail_names = set()
        r2 = self.service.upload_folder(str(self.data / "D"), transfer_id=r1["transfer_id"])
        self.assertTrue(r2["ok"])
        self.assertEqual(sorted(self.provider.path_of(f) for f in self.provider.files),
                         ["D/a.txt", "D/b.txt"])
        # the folder "D" was created once, not twice
        self.assertEqual(sum(1 for n, p in self.provider.folders.values() if n == "D" and p), 1)

    def test_not_a_directory(self):
        with self.assertRaises(TransferError):
            self.service.upload_folder(str(self.write("a.txt")))

    def test_outside_root_rejected(self):
        with self.assertRaises(TransferError) as cm:
            self.service.upload_folder(str(self.tmp))
        self.assertEqual(cm.exception.code, "path_not_allowed")


class SendTests(BaseCase):
    def _ready(self):
        res = self.service.upload_files([str(self.write("a.txt", "abc"))])
        return res["transfer_id"]

    def test_first_call_is_preview_and_sends_nothing(self):
        tid = self._ready()
        res = self.service.send_transfer(tid, ["Bob@x.com"], "Hi", "Here you go")
        self.assertEqual(res["status"], "awaiting_confirmation")
        self.assertEqual(res["preview"]["recipients"], ["bob@x.com"])
        self.assertEqual(res["preview"]["files"], 1)
        self.assertIn("confirmation_token", res)
        self.assertEqual(self.provider.share_calls, [])
        self.assertEqual(self.service.get_transfer_status(tid)["status"], "ready")

    def test_confirmed_send(self):
        tid = self._ready()
        token = self.service.send_transfer(tid, ["bob@x.com"], "Subj", "Body")["confirmation_token"]
        res = self.service.send_transfer(tid, ["bob@x.com"], "Subj", "Body", confirmation_token=token)
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "sent")
        self.assertEqual(res["shared_with"], ["bob@x.com"])
        self.assertEqual(len(self.provider.share_calls), 1)
        self.assertEqual(self.provider.share_calls[0]["message"], "Subj\n\nBody")

    def test_cannot_skip_preview_with_made_up_token(self):
        tid = self._ready()
        with self.assertRaises(TransferError) as cm:
            self.service.send_transfer(tid, ["bob@x.com"], "", "", confirmation_token="deadbeef")
        self.assertEqual(cm.exception.code, "confirmation_mismatch")
        self.assertEqual(self.provider.share_calls, [])

    def test_token_invalid_if_recipients_changed(self):
        tid = self._ready()
        token = self.service.send_transfer(tid, ["bob@x.com"], "", "")["confirmation_token"]
        with self.assertRaises(TransferError) as cm:
            self.service.send_transfer(tid, ["evil@x.com"], "", "", confirmation_token=token)
        self.assertEqual(cm.exception.code, "confirmation_mismatch")
        self.assertEqual(self.provider.share_calls, [])

    def test_token_invalid_if_files_changed_after_preview(self):
        tid = self._ready()
        token = self.service.send_transfer(tid, ["bob@x.com"], "", "")["confirmation_token"]
        self.service.upload_files([str(self.write("extra.txt"))], transfer_id=tid)
        with self.assertRaises(TransferError):
            self.service.send_transfer(tid, ["bob@x.com"], "", "", confirmation_token=token)

    def test_token_is_single_use(self):
        tid = self._ready()
        token = self.service.send_transfer(tid, ["bob@x.com"], "", "")["confirmation_token"]
        self.service.send_transfer(tid, ["bob@x.com"], "", "", confirmation_token=token)
        with self.assertRaises(TransferError) as cm:
            self.service.send_transfer(tid, ["bob@x.com"], "", "", confirmation_token=token)
        self.assertEqual(cm.exception.code, "already_sent")
        self.assertEqual(len(self.provider.share_calls), 1)

    def test_partial_failure(self):
        tid = self._ready()
        self.provider.fail_emails = {"bad@x.com"}
        rec = ["good@x.com", "bad@x.com"]
        token = self.service.send_transfer(tid, rec, "", "")["confirmation_token"]
        res = self.service.send_transfer(tid, rec, "", "", confirmation_token=token)
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "partially_sent")
        self.assertEqual(res["shared_with"], ["good@x.com"])
        self.assertEqual(res["failed"][0]["email"], "bad@x.com")
        st = self.service.get_transfer_status(tid)
        self.assertEqual(st["share_failures"][0]["email"], "bad@x.com")

    def test_send_more_recipients_later_only_shares_new_ones(self):
        tid = self._ready()
        t1 = self.service.send_transfer(tid, ["a@x.com"], "", "")["confirmation_token"]
        self.service.send_transfer(tid, ["a@x.com"], "", "", confirmation_token=t1)
        both = ["a@x.com", "b@x.com"]
        t2 = self.service.send_transfer(tid, both, "", "")
        self.assertEqual(t2["preview"]["recipients"], ["b@x.com"])
        self.assertEqual(t2["preview"]["already_had_access"], ["a@x.com"])
        self.service.send_transfer(tid, both, "", "", confirmation_token=t2["confirmation_token"])
        self.assertEqual(self.provider.share_calls[1]["emails"], ["b@x.com"])

    def test_nothing_to_send(self):
        # a transfer with no files: create via an empty folder
        (self.data / "Empty").mkdir()
        res = self.service.upload_folder(str(self.data / "Empty"))
        with self.assertRaises(TransferError) as cm:
            self.service.send_transfer(res["transfer_id"], ["a@x.com"])
        self.assertEqual(cm.exception.code, "nothing_to_send")

    def test_invalid_recipient(self):
        tid = self._ready()
        with self.assertRaises(TransferError) as cm:
            self.service.send_transfer(tid, ["nope"])
        self.assertEqual(cm.exception.code, "invalid_recipients")

    def test_cannot_modify_sent_transfer(self):
        tid = self._ready()
        token = self.service.send_transfer(tid, ["a@x.com"], "", "")["confirmation_token"]
        self.service.send_transfer(tid, ["a@x.com"], "", "", confirmation_token=token)
        with self.assertRaises(TransferError) as cm:
            self.service.upload_files([str(self.write("late.txt"))], transfer_id=tid)
        self.assertEqual(cm.exception.code, "transfer_already_sent")

    def test_unknown_transfer(self):
        with self.assertRaises(TransferError) as cm:
            self.service.send_transfer("nope", ["a@x.com"])
        self.assertEqual(cm.exception.code, "transfer_not_found")


class LinkAndStatusTests(BaseCase):
    def test_link_before_and_after_send(self):
        tid = self.service.upload_files([str(self.write("a.txt"))])["transfer_id"]
        before = self.service.get_transfer_link(tid)
        self.assertTrue(before["link"].startswith("https://"))
        self.assertEqual(before["shared_with"], [])
        self.assertIn("only you", before["access"])
        token = self.service.send_transfer(tid, ["a@x.com"], "", "")["confirmation_token"]
        self.service.send_transfer(tid, ["a@x.com"], "", "", confirmation_token=token)
        after = self.service.get_transfer_link(tid)
        self.assertEqual(after["shared_with"], ["a@x.com"])

    def test_status_summary(self):
        self.write("D/a.txt", "1234")
        self.write("D/s/b.txt", "56")
        tid = self.service.upload_folder(str(self.data / "D"))["transfer_id"]
        st = self.service.get_transfer_status(tid)
        self.assertEqual(st["status"], "ready")
        self.assertEqual(st["files_count"], 2)
        self.assertEqual(st["total_bytes"], 6)
        self.assertEqual(sorted(st["files"]), ["D/a.txt", "D/s/b.txt"])
        self.assertEqual(st["shared_with"], [])

    def test_status_unknown(self):
        with self.assertRaises(TransferError):
            self.service.get_transfer_status("nope")

    def test_state_survives_restart(self):
        tid = self.service.upload_files([str(self.write("a.txt"))])["transfer_id"]
        fresh = TransferService(self.provider, StateStore(self.settings.state_file), self.settings)
        self.assertEqual(fresh.get_transfer_status(tid)["files_count"], 1)

    def test_corrupt_state_file_is_reported_not_overwritten(self):
        self.settings.state_file.parent.mkdir(parents=True, exist_ok=True)
        self.settings.state_file.write_text("{ not json", encoding="utf-8")
        with self.assertRaises(TransferError) as cm:
            self.service.get_transfer_status("anything")
        self.assertEqual(cm.exception.code, "state_corrupt")
        self.assertEqual(self.settings.state_file.read_text(encoding="utf-8"), "{ not json")


if __name__ == "__main__":
    unittest.main()
