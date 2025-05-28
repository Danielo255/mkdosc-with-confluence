import unittest
from unittest.mock import patch, MagicMock, mock_open
import os
import hashlib
from mkdocs_with_confluence.plugin import MkdocsWithConfluence


class TestMkdocsWithConfluence(unittest.TestCase):

    def setUp(self):
        self.plugin = MkdocsWithConfluence()
        self.plugin.config = {
            "host_url": "https://fake-confluence.com/rest/api/content",
            "space": "TEST",
            "parent_page_name": "ParentPage",
            "username": "test_user",
            "password": "test_pass",
            "api_token": None,
            "enabled_if_env": None,
            "verbose": False,
            "debug": False,
            "dryrun": True,
        }

    @patch.dict(os.environ, {"MKDOCS_TO_CONFLUENCE": "1"})
    def test_on_config_enabled_by_env(self):
        self.plugin.config["enabled_if_env"] = "MKDOCS_TO_CONFLUENCE"
        self.plugin.on_config({})
        self.assertTrue(self.plugin.enabled)

    def test_on_config_dryrun_flag(self):
        os.environ["MKDOCS_TO_CONFLUENCE"] = "1"
        self.plugin.config["enabled_if_env"] = "MKDOCS_TO_CONFLUENCE"
        self.plugin.config["dryrun"] = True
        self.plugin.on_config({})
        self.assertTrue(hasattr(self.plugin, "dryrun"))
        self.assertTrue(self.plugin.dryrun)

    def test_get_file_sha1(self):
        test_data = b"test content"
        expected_hash = hashlib.sha1(test_data).hexdigest()

        with patch("builtins.open", mock_open(read_data=test_data)):
            result = self.plugin.get_file_sha1("dummy.txt")
            self.assertEqual(result, expected_hash)

    @patch("mkdocs_with_confluence.plugin.requests.Session.get")
    def test_find_page_id_page_exists(self, mock_get):
        mock_get.return_value.status_code = 200
        mock_get.return_value.json.return_value = {
            "results": [{"id": "12345"}]
        }
        result = self.plugin.find_page_id("TestPage")
        self.assertEqual(result, "12345")

    @patch("mkdocs_with_confluence.plugin.requests.Session.get")
    def test_find_page_id_page_not_exists(self, mock_get):
        mock_get.return_value.status_code = 200
        mock_get.return_value.json.return_value = {"results": []}
        result = self.plugin.find_page_id("NoPage")
        self.assertIsNone(result)

    @patch("mkdocs_with_confluence.plugin.requests.Session.get")
    def test_find_page_version(self, mock_get):
        mock_get.return_value.status_code = 200
        mock_get.return_value.json.return_value = {
            "results": [{"version": {"number": 3}}]
        }
        result = self.plugin.find_page_version("SomePage")
        self.assertEqual(result, 3)

    @patch("mkdocs_with_confluence.plugin.requests.Session.get")
    def test_find_parent_name_of_page(self, mock_get):
        # Simulate calls to find_page_id and then to retrieve ancestors
        mock_get.side_effect = [
            MagicMock(status_code=200, json=MagicMock(
                return_value={"results": [{"id": "321"}]})),
            MagicMock(status_code=200, json=MagicMock(
                return_value={"ancestors": [{"title": "ParentName"}]}))
        ]
        result = self.plugin.find_parent_name_of_page("SomePage")
        self.assertEqual(result, "ParentName")


if __name__ == "__main__":
    unittest.main()
