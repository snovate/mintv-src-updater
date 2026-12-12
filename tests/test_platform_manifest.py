import importlib.util
import json
import sys
import unittest
from pathlib import Path
from unittest import mock


MODULE_PATH = Path(__file__).resolve().parents[1] / "update_sources.py"
SPEC = importlib.util.spec_from_file_location("update_sources_platforms", MODULE_PATH)
UPDATER = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = UPDATER
SPEC.loader.exec_module(UPDATER)


class PlatformManifestTests(unittest.TestCase):
    def test_manifest_uses_single_connector_and_keeps_unknown_pending(self):
        config = {"platforms": [
            {"id": "huya", "name": "Known", "url": "https://example.com",
             "enabled": True, "catalog": True, "rooms": True, "play": True, "adapter": True},
            {"id": "catalog-only", "name": "Catalog", "url": "https://example.org",
             "enabled": True, "catalog": True, "rooms": True, "play": True, "adapter": False},
        ]}
        with mock.patch.object(UPDATER, "fetch_bytes", return_value=b"ok"):
            rows, stats = UPDATER.collect_platforms(config)
        self.assertEqual({"total": 2, "ok": 2, "failed": 0, "excludedMediaOrPlaylists": 0}, stats)
        self.assertTrue(rows[0]["enabled"])
        self.assertFalse(rows[1]["enabled"])
        self.assertEqual("native", rows[0]["connector"]["type"])
        self.assertEqual("pending", rows[1]["connector"]["type"])

    def test_failed_probe_is_retained_as_disabled_record(self):
        config = {"platforms": [
            {"id": "huya", "name": "Unstable", "url": "https://example.com",
             "enabled": True, "adapter": True},
        ]}
        with mock.patch.object(UPDATER, "fetch_bytes", side_effect=OSError("offline")):
            rows, stats = UPDATER.collect_platforms(config)
        self.assertTrue(rows[0]["enabled"])
        self.assertEqual("fail", rows[0]["probe"])
        self.assertEqual(1, stats["failed"])


if __name__ == "__main__":
    unittest.main()
