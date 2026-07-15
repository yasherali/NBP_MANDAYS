import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.sharepoint import build_graph_download_url, get_sharepoint_config, is_sharepoint_configured


class SharePointConfigTests(unittest.TestCase):
    def setUp(self):
        self.original_env = os.environ.copy()

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.original_env)

    def test_is_sharepoint_configured_requires_all_fields(self):
        os.environ.update({
            "SHAREPOINT_SITE_URL": "https://paysyslabs.sharepoint.com/sites/PMO",
            "SHAREPOINT_FILE_PATH": "/Shared Documents/NBP_Mandays_-_Tracker.xlsx",
            "SHAREPOINT_CLIENT_ID": "client-id",
            "SHAREPOINT_TENANT_ID": "tenant-id",
            "SHAREPOINT_CLIENT_SECRET": "secret",
        })
        self.assertTrue(is_sharepoint_configured())

        os.environ.pop("SHAREPOINT_CLIENT_SECRET")
        self.assertFalse(is_sharepoint_configured())

    def test_build_graph_download_url_uses_expected_graph_endpoint(self):
        config = {
            "site_url": "https://paysyslabs.sharepoint.com/sites/PMO",
            "file_path": "/Shared Documents/NBP_Mandays_-_Tracker.xlsx",
            "client_id": "client-id",
            "tenant_id": "tenant-id",
            "client_secret": "secret",
        }
        url = build_graph_download_url(config)
        self.assertIn("https://graph.microsoft.com/v1.0/sites/", url)
        self.assertIn("/drive/root:/Shared%20Documents/NBP_Mandays_-_Tracker.xlsx:/content", url)


if __name__ == "__main__":
    unittest.main()
