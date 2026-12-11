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
    def test_manifest_uses_short_wire_keys_and_adapter_gate(self):
        config = {"platforms": [
            {"id": "known", "name": "Known", "url": "https://example.com",
             "enabled": True, "catalog": True, "rooms": True, "play": True, "adapter": True},
            {"id": "catalog-only", "name": "Catalog", "url": "https://example.org",
             "enabled": True, "catalog": True, "rooms": True, "play": True, "adapter": False},
        ]}
        with mock.patch.object(UPDATER, "fetch_bytes", return_value=b"ok"):
            rows, stats = UPDATER.collect_platforms(config)
        self.assertEqual({"total": 2, "ok": 2, "failed": 0}, stats)
        self.assertEqual(1, rows[0]["en"])
        self.assertEqual(0, rows[1]["en"])
        self.assertTrue(all(len(key) <= 12 for row in rows for key in row))

    def test_failed_probe_is_retained_as_disabled_record(self):
        config = {"platforms": [
            {"id": "unstable", "name": "Unstable", "url": "https://example.com",
             "enabled": True, "adapter": True},
        ]}
        with mock.patch.object(UPDATER, "fetch_bytes", side_effect=OSError("offline")):
            rows, stats = UPDATER.collect_platforms(config)
        self.assertEqual(0, rows[0]["en"])
        self.assertEqual("fail", rows[0]["probe"])
        self.assertEqual(1, stats["failed"])


if __name__ == "__main__":
    unittest.main()
