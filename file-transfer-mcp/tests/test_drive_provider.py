"""Drive provider tests with a mocked Drive service (no network, no Google libraries needed)."""

import unittest
from pathlib import Path
from unittest.mock import MagicMock

from helpers import BaseCase
from file_transfer_mcp.errors import TransferError
from file_transfer_mcp.providers.drive import FOLDER_MIME, DriveProvider

try:
    import googleapiclient  # noqa: F401
    HAVE_GAPI = True
except ImportError:
    HAVE_GAPI = False


def make_provider(settings):
    svc = MagicMock()
    return DriveProvider(settings, service=svc), svc


class DriveProviderTests(BaseCase):
    def test_create_container_and_folder(self):
        prov, svc = make_provider(self.settings)
        svc.files.return_value.create.return_value.execute.return_value = {
            "id": "F1", "webViewLink": "https://drive.google.com/drive/folders/F1"}
        cid, link = prov.create_container("My transfer")
        self.assertEqual((cid, link), ("F1", "https://drive.google.com/drive/folders/F1"))
        body = svc.files.return_value.create.call_args.kwargs["body"]
        self.assertEqual(body, {"name": "My transfer", "mimeType": FOLDER_MIME})

        svc.files.return_value.create.return_value.execute.return_value = {"id": "F2"}
        self.assertEqual(prov.create_folder("sub", "F1"), "F2")
        body = svc.files.return_value.create.call_args.kwargs["body"]
        self.assertEqual(body, {"name": "sub", "mimeType": FOLDER_MIME, "parents": ["F1"]})

    def test_share_uses_email_notification_and_message(self):
        prov, svc = make_provider(self.settings)
        svc.permissions.return_value.create.return_value.execute.return_value = {"id": "P"}
        out = prov.share("F1", ["a@x.com", "b@x.com"], "Hello there")
        self.assertTrue(all(o.ok for o in out))
        calls = svc.permissions.return_value.create.call_args_list
        self.assertEqual(len(calls), 2)
        kw = calls[0].kwargs
        self.assertEqual(kw["fileId"], "F1")
        self.assertEqual(kw["body"], {"type": "user", "role": "reader", "emailAddress": "a@x.com"})
        self.assertTrue(kw["sendNotificationEmail"])
        self.assertEqual(kw["emailMessage"], "Hello there")

    def test_share_without_message_omits_email_message(self):
        prov, svc = make_provider(self.settings)
        prov.share("F1", ["a@x.com"], "")
        self.assertNotIn("emailMessage", svc.permissions.return_value.create.call_args.kwargs)

    @unittest.skipUnless(HAVE_GAPI, "google-api-python-client not installed")
    def test_share_failure_is_reported_per_recipient(self):
        import httplib2
        from googleapiclient.errors import HttpError

        prov, svc = make_provider(self.settings)
        err = HttpError(httplib2.Response({"status": 400}), b'{"error": {"message": "Invalid sharing request"}}')
        ok = MagicMock()
        ok.execute.return_value = {"id": "P"}
        bad = MagicMock()
        bad.execute.side_effect = err
        svc.permissions.return_value.create.side_effect = [bad, ok]
        out = prov.share("F1", ["bad@x.com", "good@x.com"], "")
        self.assertFalse(out[0].ok)
        self.assertIn("400", out[0].error)
        self.assertTrue(out[1].ok)

    def test_get_link(self):
        prov, svc = make_provider(self.settings)
        svc.files.return_value.get.return_value.execute.return_value = {"webViewLink": "https://L"}
        self.assertEqual(prov.get_link("F1"), "https://L")

    def test_missing_token_means_auth_required(self):
        prov = DriveProvider(self.settings)  # no injected service, no token file
        try:
            import google.oauth2  # noqa: F401
        except ImportError:
            self.skipTest("google-auth not installed")
        with self.assertRaises(TransferError) as cm:
            prov.get_link("F1")
        self.assertEqual(cm.exception.code, "auth_required")


if __name__ == "__main__":
    unittest.main()
