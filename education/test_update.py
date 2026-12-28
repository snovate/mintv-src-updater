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
            index = json.loads((Path(root) / "education.json").read_text(encoding="utf-8"))
            self.assertEqual(index["courses"][0]["playableCount"], 1)
            self.assertTrue((Path(root) / index["courses"][0]["lessonsUrl"]).exists())
            directory = json.loads((Path(root) / "directory.json").read_text(encoding="utf-8"))
            self.assertEqual(directory["kind"], "education-directory")
            self.assertEqual(directory["levels"][0], "province")
            start = module.now().year - (module.now().month < 9)
            self.assertEqual(index["schoolYears"][0], f"{start}-{start + 1}")
            self.assertEqual(index["courses"][0]["schoolYear"], "")
            state = json.loads((Path(root) / "catalog-state.json").read_text(encoding="utf-8"))
            self.assertEqual(state["math1"]["applicability"], [])

    def test_empty_preserves_index(self):
        with tempfile.TemporaryDirectory() as root:
            target = Path(root) / "education.json"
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

    def test_zero_playable_publishes_metadata_without_media(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)
            with patch.object(module, "probe", side_effect=ValueError("unavailable")):
                module.publish({"courses": [self.course()], "requirePlayable": True}, path)
            self.assertTrue((path / "education.json").exists())
            self.assertTrue((path / "catalog-state.json").exists())
            self.assertEqual(json.loads((path / "status.json").read_text())["publication"], "ready-no-playable")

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
            index = json.loads((Path(root) / "education.json").read_text(encoding="utf-8"))
            self.assertEqual(index["courses"][0]["playableCount"], 0)

    def test_hls_key_cannot_be_hidden_by_later_none(self):
        text = b'#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI="key"\n#EXT-X-KEY:METHOD=NONE\nseg.ts'
        with patch.object(module, "fetch", return_value=(text, "https://example.org/a.m3u8", 1)):
            with self.assertRaises(ValueError):
                module.probe({"url": "https://example.org/a.m3u8"})

    def test_framework_independent_of_courses(self):
        data = json.loads(Path(__file__).with_name("framework.json").read_text(encoding="utf-8"))
        regions = data["regions"]
        self.assertTrue(any(r["name"] == "湖北省" and not r["parent"] for r in regions))
        self.assertEqual(sum(r["parent"] == "420000" for r in regions), 17)
        self.assertEqual(data["grades"][0], "一年级")
        self.assertEqual(data["grades"][-1], "高三")
        self.assertEqual(data["textbookAssignments"], [])
        codes = {r["code"] for r in regions}
        self.assertEqual(len(codes), len(regions))
        self.assertTrue(all(not r["parent"] or r["parent"] in codes for r in regions))
        self.assertTrue(any(r["name"] == "广东省" and not r["parent"] for r in regions))

    def test_explicit_media_objects_and_extensionless_urls(self):
        from media import candidates
        result = candidates({"ti_items": [{"ti_storages": [
            {"url": "https://example.org/stream?token=abc"}]}],
            "preview": {"url": "https://example.org/preview.mp4"},
            "other": "https://example.org/video.mp4?signature=abc"})
        self.assertEqual({r["url"] for r in result}, {
            "https://example.org/stream?token=abc",
            "https://example.org/video.mp4?signature=abc"})

    def test_images_and_arbitrary_webpages_not_media_candidates(self):
        from media import candidates
        self.assertEqual(candidates({"url": "https://example.org/lesson",
                                     "ti_storages": ["https://example.org/cover.jpg"]}), [])

    def test_null_course_tree_and_optional_properties(self):
        from smartedu import collect, BASE
        ident = "null-tree"
        shard = BASE + "/catalog.json"
        raw = {"id": ident, "title": "Catalog", "status": "ONLINE",
               "custom_properties": None,
               "tag_list": [{"tag_dimension_id": "zxxxd", "tag_name": "小学"}]}
        documents = {
            BASE + "/ndrs/national_lesson/teachingmaterials/version/data_version.json": {"urls": [shard]},
            shard: [raw],
            BASE + f"/ndrs/national_lesson/teachingmaterials/{ident}/resources/parts.json": None,
            BASE + f"/ndrv2/national_lesson/trees/{ident}.json": None,
        }
        def fetch(url):
            return json.dumps(documents[url]).encode(), url, 1
        courses, status = collect({"batchSize": 1}, fetch)
        self.assertEqual(status["errors"], [])
        self.assertEqual(len(courses), 1)
        self.assertEqual(courses[0]["lessons"], [])
        self.assertEqual(courses[0]["cover"], "")

    def test_restricted_discovery_is_not_reported_as_missing_media(self):
        self.assertEqual(module.failure_code(["Public lesson detail: HTTP Error 403"], 0),
                         "access-restricted")
        self.assertEqual(module.failure_code([], 0), "no-public-media")


if __name__ == "__main__":
    unittest.main()
