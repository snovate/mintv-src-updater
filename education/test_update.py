import importlib.util
import json
import datetime as dt
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("education_update", Path(__file__).with_name("update.py"))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class EducationTests(unittest.TestCase):
    def course(self):
        return dict(id="math1", title="Math", grade="1", subject="Math", edition="Edition",
                    term="First", lessons=[dict(id="one", title="Lesson 1",
                    candidates=[dict(url="https://example.org/a.mp4")])])

    def test_publish_and_sort(self):
        with tempfile.TemporaryDirectory() as root, patch.object(module, "probe", return_value={
                "url": "https://example.org/a.mp4", "latencyMs": 5,
                "validUntil": (module.now() + dt.timedelta(hours=1)).isoformat()}):
            module.publish({"courses": [self.course()]}, Path(root))
            index = json.loads((Path(root) / "index.json").read_text())
            self.assertEqual(index["courses"][0]["playableCount"], 1)
            self.assertTrue((Path(root) / index["courses"][0]["lessonsUrl"]).exists())
            directory = json.loads((Path(root) / "directory.json").read_text(encoding="utf-8"))
            self.assertEqual(directory["kind"], "education-directory")
            self.assertEqual(directory["levels"][0], "province")

    def test_empty_preserves_index(self):
        with tempfile.TemporaryDirectory() as root:
            target = Path(root) / "index.json"
            target.write_text('{"courses":[]}')
            with self.assertRaises(ValueError):
                module.publish({}, Path(root))
            self.assertEqual(target.read_text(), '{"courses":[]}')

    def test_page_not_media(self):
        with patch.object(module, "fetch", return_value=(b"<html>Login</html>", "https://example.org/", 1)):
            with self.assertRaises(ValueError):
                module.probe({"url": "https://example.org/"})

    def test_region_needs_evidence(self):
        with tempfile.TemporaryDirectory() as root:
            course = self.course()
            course["city"] = "Wuhan"
            with self.assertRaises(ValueError):
                module.publish({"courses": [course]}, Path(root))

    def test_localhost_rejected(self):
        with self.assertRaises(ValueError):
            module.validate_url("http://127.0.0.1/a")

    def test_zero_playable_blocks_replacement(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)
            with patch.object(module, "probe", side_effect=ValueError("unavailable")):
                with self.assertRaises(ValueError):
                    module.publish({"courses": [self.course()], "requirePlayable": True}, path)
            self.assertFalse((path / "index.json").exists())
            self.assertTrue((path / "catalog-state.json").exists())
            self.assertEqual(json.loads((path / "status.json").read_text())["publication"], "blocked")

    def test_year_needs_evidence(self):
        with tempfile.TemporaryDirectory() as root:
            course = self.course()
            course["schoolYear"] = "2026-2027"
            with self.assertRaises(ValueError):
                module.publish({"courses": [course]}, Path(root))

    def test_concurrent_publisher_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            with module.publisher_lock(Path(root)):
                with self.assertRaises(OSError):
                    module.publish({}, Path(root))

    def test_failed_probe_not_playable(self):
        with tempfile.TemporaryDirectory() as root, patch.object(module, "probe", side_effect=ValueError("HTTP 403")):
            module.publish({"courses": [self.course()]}, Path(root))
            index = json.loads((Path(root) / "index.json").read_text())
            self.assertEqual(index["courses"][0]["playableCount"], 0)

    def test_hls_key_cannot_be_hidden_by_later_none(self):
        text = b'#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI="key"\n#EXT-X-KEY:METHOD=NONE\nseg.ts'
        with patch.object(module, "fetch", return_value=(text, "https://example.org/a.m3u8", 1)):
            with self.assertRaises(ValueError):
                module.probe({"url": "https://example.org/a.m3u8"})


if __name__ == "__main__":
    unittest.main()
