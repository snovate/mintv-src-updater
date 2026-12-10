import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import migrate_vod
import vod_wire


class ClientMigrationTests(unittest.TestCase):
    def test_metadata_migration_preserves_source_settings_and_mode(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("vod-yes.json", "vod-not.json"):
                (root / name).write_text(json.dumps({"payload": {
                    "mode": 1, "spider": "", "parses": [{"name": "existing"}],
                    "sites": [{"key": "one", "api": "https://example.test",
                               "playerType": 3, "customSetting": "retained"}]
                }}), encoding="utf-8")
            snapshot = vod_wire.compact({"sites": [{
                "key": "one", "api": "https://example.test",
                "xmintvCategories": [{"type_id": "3", "type_name": "动作片"}]
            }]})
            migrate_vod.client_assets(root, snapshot)
            for name in ("vod-yes.json", "vod-not.json"):
                payload = json.loads((root / name).read_text(encoding="utf-8"))["payload"]
                self.assertEqual(1, payload["mode"])
                self.assertEqual([{"name": "existing"}], payload["parses"])
                self.assertEqual(1, len(payload["sites"]))
                site = payload["sites"][0]
                self.assertEqual(3, site["playerType"])
                self.assertEqual("retained", site["customSetting"])
                self.assertIn("film/动作", site["xmintvCategories"][0]["fixed"])
