import importlib.util
import json
import datetime as dt
from pathlib import Path
import tempfile
import threading
import urllib.error
import urllib.parse
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("education_update", Path(__file__).with_name("update.py"))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class EducationTests(unittest.TestCase):
    def test_album_filter_cannot_synthesize_undiscovered_albums(self):
        from cctv_education import collect
        courses, report = collect({"pages": [], "albumIds": ["VIDAmissing"]},
                                  lambda url: self.fail("No URL may be guessed"))
        self.assertEqual(courses, [])
        self.assertEqual(report["requestedAlbumsNotDiscovered"], ["VIDAmissing"])
        self.assertFalse(report["albumLimitTruncated"])

    def test_catalog_discovery_follows_labelled_official_lessons_only(self):
        from cctv_education import discover_albums
        calls = []
        def fetch(url):
            calls.append(url)
            if url.endswith("index.shtml"):
                body = ('<a href="/2020/02/11/VIDEabc.shtml">同上一堂课 初中数学</a>'
                        '<a href="https://other.org/2020/02/11/VIDEbad.shtml">同上一堂课</a>'
                        '<a href="/2020/02/11/VIDEother.shtml">无关视频</a>')
            else:
                body = 'var videotvCodes = "VIDApublic";'
            return body.encode(), url, 1
        albums, report = discover_albums(["https://edu.cctv.com/index.shtml"], fetch)
        self.assertEqual(set(albums), {"VIDApublic"})
        self.assertEqual(len(calls), 2)
        self.assertEqual(report["errors"], [])
        self.assertFalse(report["truncated"])
        albums, report = discover_albums(["https://edu.cctv.com/index.shtml"], fetch, 0)
        self.assertEqual(albums, {})
        self.assertTrue(report["truncated"])

    def test_gap_scheduler_prioritizes_uncovered_grades_and_missing_nodes(self):
        from scheduling import select_batch
        pairs = [({"id": ident}, {"zxxnj": grade}) for ident, grade in
                 [("one", "一年级"), ("seven-a", "七年级"), ("seven-b", "七年级")]]
        coverage = {"grades": {"一年级": {"uniquePlayableVideos": 100},
                               "七年级": {"uniquePlayableVideos": 0}},
                    "gaps": [{"course": "smartedu:seven-b"}]}
        self.assertEqual([p[0]["id"] for p in select_batch(pairs, {}, 2, coverage)],
                         ["seven-b", "one"])
        self.assertEqual(select_batch(pairs, {"seven-b": 123}, 1, coverage)[0][0]["id"],
                         "seven-a")
        self.assertEqual(select_batch(pairs, {"one": -1}, 1, coverage)[0][0]["id"], "one")

    def test_backfill_jobs_keep_official_evidence_and_deduplicate(self):
        from coverage_audit import backfill_jobs, summarize
        course = {"id": "smartedu:a", "grade": "七年级", "subject": "数学",
                  "curriculumEvidence": "https://example.org/tree.json",
                  "curriculum": [{"id": "one", "title": "One"}]}
        audit = summarize([course], {}, {"textbooks": []})
        audit["gaps"].append(audit["gaps"][-1])
        jobs = backfill_jobs([course], audit)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["evidenceUrl"], course["curriculumEvidence"])
        self.assertEqual(jobs[0]["action"], "recollect-public-course-detail")
        self.assertNotIn("media", jobs[0])

    def test_unscoped_resource_ids_do_not_merge_different_media(self):
        from coverage_audit import summarize
        course = {"id": "a", "grade": "一年级"}
        lessons = [{"media": [{"resourceId": "1", "url": "https://example.org/a.mp4"},
                              {"resourceId": "1", "url": "https://other.org/b.mp4"}]}]
        self.assertEqual(summarize([course], {"a": lessons}, {})["uniquePlayableVideos"], 2)

    def test_cctv_discovers_advertised_pages_without_adding_non_teaching_albums(self):
        import cctv_education
        visited = []
        def fetch(url):
            if url == "https://edu.cctv.com/ykt/":
                return b'<a href="?pagenum=PAGEnew">school</a>', url, 1
            if url.startswith(cctv_education.ALBUMS):
                query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
                visited.append(query["id"])
                return json.dumps({"data": {"list": [
                    {"id": "VIDAaccounting", "title": "注册会计师"}]}}).encode(), url, 1
            raise AssertionError(url)
        courses, report = cctv_education.collect({"pages": ["PAGEold"],
                    "discoveryPages": ["https://edu.cctv.com/ykt/"]}, fetch)
        self.assertEqual(visited, ["PAGEold", "PAGEnew"])
        self.assertEqual(courses, [])
        self.assertEqual(report["discoveredPages"], visited)

    def test_subject_aliases_preserve_original_classification(self):
        from classification import normalize
        row = normalize({"grade": "七年级", "subject": "生物"})
        self.assertEqual(row["subject"], "生物学")
        self.assertEqual(row["rawClassification"]["subject"], "生物")
        self.assertEqual(normalize(row), row)

    def test_discovery_reads_namespaced_sitemap_and_limits_hosts(self):
        from discovery import collect
        requested = []
        def fetch(url):
            requested.append(url)
            if url.endswith(".xml"):
                return (b'<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                        b'<url><loc>https://example.org/lesson</loc></url>'
                        b'<url><loc>https://external.org/lesson</loc></url></urlset>', url, 1)
            return b'<title>Lesson</title>', url, 1
        courses, report = collect({"sources": [{"id": "map",
            "sitemaps": ["https://example.org/sitemap.xml"], "maxPages": 4,
            "maxDepth": 1, "followPattern": "/lesson"}]}, fetch)
        self.assertEqual(courses, [])
        self.assertEqual(requested, ["https://example.org/sitemap.xml", "https://example.org/lesson"])
        self.assertEqual(report["sources"][0]["pages"], 2)

    def test_discovery_failed_requests_consume_budget(self):
        from discovery import collect
        requested = []
        def fetch(url):
            requested.append(url)
            raise urllib.error.HTTPError(url, 404, "missing", {}, None)
        _, report = collect({"sources": [{"id": "broken", "maxPages": 1,
            "seeds": ["https://example.org/a", "https://example.org/b"]}]}, fetch)
        self.assertEqual(len(requested), 1)
        row = report["sources"][0]
        self.assertTrue(row["budgetExhausted"])
        self.assertEqual(row["errors"][0]["httpStatus"], 404)
        self.assertEqual(row["errors"][0]["path"], "/a")

    def test_grade_ranges_do_not_invent_stage_assignments(self):
        from classification import normalize, title_volume
        self.assertEqual(normalize({"grade": "一至二年级"})["applicableGrades"],
                         ["一年级", "二年级"])
        self.assertEqual(normalize({"grade": "初中"})["applicableGrades"], [])
        self.assertEqual(normalize({"grade": "高一年级"})["grade"], "高一")
        self.assertEqual(title_volume("七年级 数学 上册 第三课"), "上册")
        self.assertEqual(title_volume("高一数学 选择性必修 第二章"), "")
        self.assertEqual(title_volume("数学 选择性必修二"), "选择性必修二")

    def test_discovery_is_bounded_and_does_not_publish_links_as_courses(self):
        from discovery import collect
        seen = []
        def fetch(url):
            seen.append(url)
            return (b'<title>Course</title><a href="/lesson?token=private">lesson</a>'
                    b'<a href="https://other.org/course">external</a>'
                    b'<source src="/lesson.mp4">', url, 1)
        courses, report = collect({"sources": [{"id": "test", "seeds": ["https://example.org/"],
                                  "mode": "discover", "maxPages": 2, "maxDepth": 2,
                                  "followPattern": "/lesson"}]}, fetch)
        self.assertEqual(courses, [])
        self.assertEqual(len(seen), 2)
        self.assertNotIn("private", json.dumps(report))
        self.assertTrue(all(url.startswith("https://example.org/") for url in seen))

    def test_public_page_requires_explicit_course_metadata_and_media(self):
        from discovery import collect
        def fetch(url):
            return b'<title>Lesson</title><video src="/teaching.mp4"></video>', url, 1
        source = {"id": "test", "seeds": ["https://example.org/lesson"],
                  "mode": "collect", "lessonTitlePattern": "^Lesson$",
                  "course": {"grade": "高一年级", "subject": "数学",
                             "edition": "未标注版本", "term": "未标注册次"}}
        courses, _ = collect({"sources": [source]}, fetch)
        self.assertEqual(len(courses), 1)
        self.assertEqual(courses[0]["grade"], "高一")
        self.assertEqual(courses[0]["lessons"][0]["candidates"][0]["url"],
                         "https://example.org/teaching.mp4")
        source["course"].pop("grade")
        self.assertEqual(collect({"sources": [source]}, fetch)[0], [])

    def test_coverage_counts_unique_media_and_requires_evidenced_baseline(self):
        from coverage_audit import summarize
        courses = [{"id": "a", "grade": "一年级", "source": "one"},
                   {"id": "b", "grade": "一年级", "source": "two"}]
        lesson = {"id": "l", "media": [{"url": "https://example.org/one.mp4"}]}
        result = summarize(courses, {"a": [lesson], "b": [lesson]}, {"textbooks": []})
        self.assertEqual(result["uniquePlayableVideos"], 1)
        self.assertEqual(result["grades"]["一年级"]["lessonAssociations"], 2)
        self.assertIsNone(result["coverageRatio"])
        with self.assertRaises(ValueError):
            summarize(courses, {}, {"textbooks": [{"id": "book"}]})

    def test_official_curriculum_nodes_are_not_claimed_as_full_textbook_coverage(self):
        from coverage_audit import summarize
        course = {"id": "book", "grade": "七年级",
                  "curriculumEvidence": "https://example.org/tree.json",
                  "curriculum": [{"id": "one", "title": "One"}, {"id": "two", "title": "Two"}]}
        result = summarize([course], {"book": [{"id": "lesson", "chapterIds": ["one"],
                           "media": [{"url": "https://example.org/video.mp4"}]}]}, {"textbooks": []})
        self.assertEqual(result["advertisedCurriculumNodes"], 2)
        self.assertEqual(result["matchedCurriculumNodes"], 1)
        self.assertIsNone(result["coverageRatio"])

    def test_cctv_mixed_subject_and_art_albums_are_collected(self):
        import cctv_education
        def fetch(url):
            query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
            if url.startswith(cctv_education.ALBUMS + "?"):
                result = {"data": {"list": [
                    {"id": "VIDAmixed", "title": "同上一堂课高三知识点串讲"},
                    {"id": "VIDAart", "title": "少儿美术课堂"},
                    {"id": "VIDAunrelated", "title": "亲子数学游戏"}]}}
            elif url.startswith(cctv_education.LESSONS + "?"):
                rows = ([{"guid": "a" * 32, "title": "高三物理 知识点串讲"},
                         {"guid": "b" * 32, "title": "高三化学 知识点串讲"},
                         {"guid": "c" * 32, "title": "无学科标注的课程"}]
                        if query["id"] == "VIDAmixed" else
                        [{"guid": "d" * 32, "title": "人美版二年级美术 小花猫在睡觉"}])
                result = {"data": {"list": rows}}
            else:
                result = {"hls_url": "https://example.org/lesson.m3u8"}
            return json.dumps(result).encode(), url, 1

        courses, report = cctv_education.collect({"pages": ["PAGEtest"]}, fetch)
        self.assertEqual(report["selected"], 2)
        self.assertEqual(report["lessons"], 3)
        self.assertEqual({c["subject"] for c in courses}, {"物理", "化学", "美术"})
        self.assertEqual(len({c["id"] for c in courses}), 3)
        self.assertEqual(next(c for c in courses if c["subject"] == "美术")["grade"], "二年级")

    def test_public_teaching_catalog_keeps_upstream_grades_and_skips_vip(self):
        import cctv_education
        guid = "a" * 32

        def fetch(url):
            if url.startswith(cctv_education.ALBUMS + "?"):
                result = {"data": {"list": [{"id": "VIDAone", "title": "同上一堂课初中数学"}]}}
            elif url.startswith(cctv_education.LESSONS + "?"):
                result = {"data": {"total": 2, "list": [
                    {"guid": guid, "title": "初中数学 八年级下 二次根式"},
                    {"guid": "b" * 32, "title": "付费课", "vip_flag": "1"}]}}
            else:
                result = {"hls_url": "https://example.org/teaching.m3u8"}
            return json.dumps(result).encode(), url, 1

        courses, report = cctv_education.collect({}, fetch)
        self.assertEqual(report["lessons"], 1)
        self.assertEqual(courses[0]["grade"], "八年级")
        self.assertEqual(courses[0]["term"], "下学期")
        self.assertEqual(courses[0]["schoolYear"], "未标注学年")
        self.assertEqual(courses[0]["lessons"][0]["candidates"][0]["url"],
                         "https://example.org/teaching.m3u8")
        self.assertEqual(courses[0]["lessons"][0]["candidates"][0]["resourceId"], guid)

    def test_cctv_pages_and_lessons_follow_pagination_without_total(self):
        import cctv_education
        album = {"id": "VIDAelementary", "title": "同上一堂课小学一年级数学"}
        requested_pages = []

        def fetch(url):
            query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
            if url.startswith(cctv_education.ALBUMS + "?"):
                requested_pages.append(("album", query["id"], query["p"]))
                if query["p"] == "1":
                    rows = [{"id": f"VIDAother{number}", "title": "其他公开专题"}
                            for number in range(50)]
                    return json.dumps({"data": {"total": 51, "list": rows}}).encode(), url, 1
                return json.dumps({"data": {"total": 51, "list": [album]}}).encode(), url, 1
            if url.startswith(cctv_education.LESSONS + "?"):
                requested_pages.append(("lesson", query["id"], query["p"]))
                if query["p"] == "1":
                    rows = [{"guid": f"{number:032x}", "title": "小学一年级下 数学课"}
                            for number in range(1, 21)]
                    return json.dumps({"data": {"list": rows}}).encode(), url, 1
                row = {"guid": f"{21:032x}", "title": "小学一年级下 数学课"}
                duplicate = {"guid": f"{1:032x}", "title": "小学一年级下 数学课"}
                return json.dumps({"data": {"list": [duplicate, row]}}).encode(), url, 1
            return json.dumps({"hls_url": "https://example.org/lesson.m3u8"}).encode(), url, 1

        courses, report = cctv_education.collect({
            "pages": ["PAGEelementary"], "albumPages": 2, "lessonPages": 3,
        }, fetch)
        self.assertIn(("album", "PAGEelementary", "2"), requested_pages)
        self.assertIn(("lesson", "VIDAelementary", "2"), requested_pages)
        self.assertEqual(report["lessons"], 21)
        self.assertEqual(len(courses[0]["lessons"]), 21)

    def test_cctv_retries_transient_but_not_authorization_errors(self):
        import cctv_education
        album = {"id": "VIDAelementary", "title": "同上一堂课小学一年级数学"}
        calls = {}

        def fetch(url):
            calls[url] = calls.get(url, 0) + 1
            if url.startswith(cctv_education.ALBUMS + "?") and calls[url] == 1:
                raise TimeoutError("timed out")
            if url.startswith(cctv_education.ALBUMS + "?"):
                return json.dumps({"data": {"total": 1, "list": [album]}}).encode(), url, 1
            if url.startswith(cctv_education.LESSONS + "?"):
                return json.dumps({"data": {"total": 0, "list": []}}).encode(), url, 1
            raise AssertionError("No lesson resolver should be requested")

        with patch.object(cctv_education.time, "sleep"):
            _, report = cctv_education.collect({"pages": ["PAGEelementary"]}, fetch)
        album_url = next(url for url in calls if url.startswith(cctv_education.ALBUMS))
        self.assertEqual(calls[album_url], 2)
        self.assertEqual(report["errors"], [])

        denied_calls = 0
        def denied(url):
            nonlocal denied_calls
            denied_calls += 1
            raise urllib.error.HTTPError(url, 403, "forbidden", {}, None)

        with patch.object(cctv_education.time, "sleep"):
            with self.assertRaises(urllib.error.HTTPError):
                cctv_education.collect({"pages": ["PAGEelementary"]}, denied)
        self.assertEqual(denied_calls, 1)

    def test_public_resolver_retained_only_after_media_verification(self):
        candidate = {"url": "https://example.org/lesson.m3u8",
                     "resolver": "cctv-public", "resourceId": "a" * 32}
        with patch.object(module, "video_sample", return_value=(b"\x47video", 12)), \
                patch.object(module, "decode_sample", return_value={"width": 480, "height": 270}):
            result = module.probe(candidate)
            self.assertEqual(result["resolver"], "cctv-public")
            self.assertEqual(result["resourceId"], "a" * 32)
            self.assertEqual(result["verification"], "bounded-video-frame")
            with self.assertRaises(ValueError):
                module.probe({**candidate, "resourceId": "../arbitrary"})

    def test_lesson_probes_are_bounded_and_preserve_source_order(self):
        barrier = threading.Barrier(4)
        lock = threading.Lock()
        active, maximum = 0, 0
        course = self.course()
        course["lessons"] = [
            {"id": str(number), "title": f"Lesson {number}",
             "candidates": [{"url": f"https://example.org/{number}.mp4"}]}
            for number in range(8)]

        def probe(candidate):
            nonlocal active, maximum
            with lock:
                active += 1
                maximum = max(active, maximum)
            try:
                barrier.wait(timeout=5)
                return {"url": candidate["url"], "latencyMs": 5,
                        "verification": "bounded-video-frame",
                        "validUntil": (module.now() + dt.timedelta(hours=1)).isoformat()}
            finally:
                with lock:
                    active -= 1

        with tempfile.TemporaryDirectory() as root, patch.object(module, "probe", side_effect=probe):
            module.publish({"courses": [course]}, Path(root))
            index = json.loads((Path(root) / "education.json").read_text(encoding="utf-8"))
            payload = json.loads((Path(root) / index["courses"][0]["lessonsUrl"]).read_text(encoding="utf-8"))
        self.assertEqual(maximum, 4)
        self.assertEqual([row["id"] for row in payload["lessons"]], [str(n) for n in range(8)])
        self.assertTrue(all(row["media"] for row in payload["lessons"]))

    def test_restricted_candidate_backoff_and_revision(self):
        rejected = {}
        candidate = {"url": "https://example.org/lesson.mp4"}
        with patch.object(module, "probe", side_effect=ValueError("HTTP 401")) as probe:
            for _ in range(2):
                with self.assertRaises(ValueError):
                    module.verified_candidate(candidate, rejected, "one")
            self.assertEqual(probe.call_count, 1)
            with self.assertRaises(ValueError):
                module.verified_candidate(candidate, rejected, "two")
            self.assertEqual(probe.call_count, 2)
        with patch.object(module, "probe") as probe:
            with self.assertRaises(ValueError):
                module.verified_candidate({**candidate, "requiresLogin": True}, {})
            probe.assert_not_called()

    def course(self):
        return dict(id="math1", title="Math", grade="1", subject="Math", edition="Edition",
                    term="First", lessons=[dict(id="one", title="Lesson 1",
                    candidates=[dict(url="https://example.org/a.mp4")])])

    def test_metadata_refresh_preserves_resolved_lessons(self):
        with tempfile.TemporaryDirectory() as root, patch.object(module, "probe", return_value={
                "url": "https://example.org/a.mp4", "latencyMs": 5,
                "verification": "bounded-video-frame",
                "validUntil": (module.now() + dt.timedelta(hours=1)).isoformat()}):
            output = Path(root)
            module.publish({"courses": [self.course()]}, output)
            before = json.loads((output / "education.json").read_text(encoding="utf-8"))["courses"][0]
            metadata = {**self.course(), "lessons": [], "discoveryOnly": True}
            module.publish({"courses": [metadata]}, output)
            after = json.loads((output / "education.json").read_text(encoding="utf-8"))["courses"][0]
            self.assertEqual(after["lessonsUrl"], before["lessonsUrl"])
            self.assertEqual(after["playableCount"], 1)
            self.assertEqual(after["lessonCount"], 1)

    def test_fresh_media_is_reused_without_reprobe(self):
        with tempfile.TemporaryDirectory() as root, patch.object(module, "probe", return_value={
                "url": "https://example.org/a.mp4", "latencyMs": 5,
                "verification": "bounded-video-frame",
                "validUntil": (module.now() + dt.timedelta(hours=1)).isoformat()}) as probe:
            output = Path(root)
            module.publish({"courses": [self.course()]}, output)
            module.publish({"courses": [self.course()]}, output)
            self.assertEqual(probe.call_count, 1)

    def test_changed_headers_require_reprobe(self):
        with tempfile.TemporaryDirectory() as root, patch.object(module, "probe", return_value={
                "url": "https://example.org/a.mp4", "latencyMs": 5,
                "verification": "bounded-video-frame",
                "validUntil": (module.now() + dt.timedelta(hours=1)).isoformat()}) as probe:
            output = Path(root)
            module.publish({"courses": [self.course()]}, output)
            changed = self.course()
            changed["lessons"][0]["candidates"][0]["headers"] = {"Referer": "https://example.org/"}
            module.publish({"courses": [changed]}, output)
            self.assertEqual(probe.call_count, 2)

    def test_only_verified_media_is_fresh(self):
        deadline = (module.now() + dt.timedelta(hours=1)).isoformat()
        self.assertFalse(module._media_is_fresh({"validUntil": deadline}))
        self.assertFalse(module._media_is_fresh({
            "validUntil": deadline, "verification": "metadata-only"}))
        self.assertTrue(module._media_is_fresh({
            "validUntil": deadline, "verification": "bounded-video-frame"}))

    def test_expired_media_is_reprobed(self):
        with tempfile.TemporaryDirectory() as root, patch.object(module, "probe", side_effect=[
                {"url": "https://example.org/a.mp4", "latencyMs": 5,
                 "verification": "bounded-video-frame",
                 "validUntil": (module.now() - dt.timedelta(minutes=1)).isoformat()},
                {"url": "https://example.org/a.mp4", "latencyMs": 6,
                 "verification": "bounded-video-frame",
                 "validUntil": (module.now() + dt.timedelta(hours=1)).isoformat()},
        ]) as probe:
            output = Path(root)
            module.publish({"courses": [self.course()]}, output)
            module.publish({"courses": [self.course()]}, output)
            self.assertEqual(probe.call_count, 2)

    def test_metadata_only_course_is_not_playable(self):
        with tempfile.TemporaryDirectory() as root:
            module.publish({"courses": [{**self.course(), "lessons": [],
                                        "discoveryOnly": True}]}, Path(root))
            row = json.loads((Path(root) / "education.json").read_text(encoding="utf-8"))["courses"][0]
            self.assertEqual(row["discoveryStatus"], "metadata-only")
            self.assertEqual(row["playableCount"], 0)
            self.assertEqual(row["lessonCount"], 0)

    def test_smartedu_enumerates_metadata_outside_detail_batch(self):
        from smartedu import collect, BASE
        shard = BASE + "/catalog.json"
        rows = [{"id": ident, "title": ident, "status": "ONLINE",
                 "tag_list": [{"tag_dimension_id": "zxxxd", "tag_name": "小学"}]}
                for ident in ("a", "b", "c")]
        documents = {
            BASE + "/ndrs/national_lesson/teachingmaterials/version/data_version.json": {"urls": [shard]},
            shard: rows,
        }
        requested = []
        def fetch(url):
            requested.append(url)
            return json.dumps(documents.get(url, [])).encode(), url, 1
        courses, report = collect({"batchSize": 1, "includeMetadata": True}, fetch)
        self.assertEqual({row["id"] for row in courses}, {"smartedu:a", "smartedu:b", "smartedu:c"})
        self.assertEqual(sum(bool(row.get("discoveryOnly")) for row in courses), 2)
        self.assertEqual(report["collected"], 1)
        self.assertEqual(report["metadata"], 3)
        self.assertEqual(report["remaining"], 2)
        self.assertEqual(sum("/trees/" in url for url in requested), 1)

    def test_smartedu_retries_transient_fetch_failures(self):
        from smartedu import collect, BASE
        shard = BASE + "/catalog.json"
        documents = {
            BASE + "/ndrs/national_lesson/teachingmaterials/version/data_version.json": {"urls": [shard]},
            shard: [],
        }
        calls = {}
        def fetch(url):
            calls[url] = calls.get(url, 0) + 1
            if calls[url] == 1:
                raise TimeoutError("TLS handshake timed out")
            return json.dumps(documents[url]).encode(), url, 1
        with patch("smartedu.time.sleep"):
            courses, status = collect({"batchSize": 1}, fetch)
        self.assertEqual(courses, [])
        self.assertEqual(status["errors"], [])
        self.assertEqual(calls[BASE + "/ndrs/national_lesson/teachingmaterials/version/data_version.json"], 2)

    def test_publish_and_sort(self):
        with tempfile.TemporaryDirectory() as root, patch.object(module, "probe", return_value={
                "url": "https://example.org/a.mp4", "latencyMs": 5,
                "verification": "bounded-video-frame",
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

    def test_nested_login_candidates_excluded_without_losing_public_alternative(self):
        from media import candidates
        resources = {"items": [
            {"requiresLogin": True, "playUrl": "https://example.org/login.mp4"},
            {"requiresAuthorization": "true", "playUrl": "https://example.org/token.mp4"},
            {"playUrl": "https://example.org/public.mp4"}]}
        self.assertEqual([row["url"] for row in candidates(resources)],
                         ["https://example.org/public.mp4"])

    def test_expired_media_removed_from_retained_lesson_document(self):
        with tempfile.TemporaryDirectory() as root:
            output = Path(root)
            with patch.object(module, "probe", return_value={
                    "url": "https://example.org/a.mp4", "latencyMs": 5,
                    "verification": "bounded-video-frame",
                    "validUntil": (module.now() + dt.timedelta(hours=1)).isoformat()}):
                module.publish({"courses": [self.course()]}, output)
            future = module.now() + dt.timedelta(hours=2)
            other = self.course()
            other["id"] = "other"
            other["lessons"] = []
            with patch.object(module, "now", return_value=future):
                # Retained entries are merged when an independent catalog fails.
                with patch.object(module, "fetch", side_effect=TimeoutError("timeout")):
                    module.publish({"courses": [other], "catalogs": ["https://example.org/offline"]}, output)
            index = json.loads((output / "education.json").read_text(encoding="utf-8"))
            course = next(row for row in index["courses"] if row["id"] == "math1")
            self.assertEqual(course["playableCount"], 0)
            lesson = json.loads((output / course["lessonsUrl"]).read_text(encoding="utf-8"))["lessons"][0]
            self.assertEqual(lesson["media"], [])
            self.assertEqual(lesson["diagnosticCode"], "verification-expired")

    def test_expiring_success_is_prioritized_for_refresh(self):
        with tempfile.TemporaryDirectory() as root:
            output = Path(root)
            module.atomic(output / "education.json", {"courses": [
                {"id": "smartedu:one", "playableCount": 1, "lessonsUrl": "one.json"}]})
            module.atomic(output / "one.json", {"lessons": [{"media": [
                {"validUntil": (module.now() + dt.timedelta(hours=1)).isoformat()}]}]})
            checkpoint = {"one": "same", "_attempts": {"one": 123}}
            module.refresh_due(checkpoint, output)
            self.assertNotIn("one", checkpoint)
            self.assertEqual(checkpoint["_attempts"]["one"], -1)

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

    def test_protected_media_not_published_as_public_candidate(self):
        from media import candidates, protected
        video = {"ti_items": [{"custom_properties": {"encryption": "drm"},
                              "ti_storages": ["https://example.org/protected.m3u8"]},
                             {"ti_storages": ["https://example.org/public.mp4"]}]}
        self.assertTrue(protected(video))
        self.assertEqual([item["url"] for item in candidates(video)],
                         ["https://example.org/public.mp4"])
        self.assertEqual(module.failure_code(["Protected media requires authorization"], 0),
                         "protected-media")

    def test_parser_revision_recollects_unchanged_course(self):
        from smartedu import collect, BASE, PARSER_REVISION
        ident = "revision"
        shard = BASE + "/catalog.json"
        raw = {"id": ident, "title": "Catalog", "status": "ONLINE", "update_time": "same",
               "tag_list": [{"tag_dimension_id": "zxxxd", "tag_name": "小学"}]}
        documents = {
            BASE + "/ndrs/national_lesson/teachingmaterials/version/data_version.json": {"urls": [shard]},
            shard: [raw],
            BASE + f"/ndrs/national_lesson/teachingmaterials/{ident}/resources/parts.json": [],
            BASE + f"/ndrv2/national_lesson/trees/{ident}.json": [],
        }
        checkpoint = {ident: "same"}
        courses, status = collect({"batchSize": 1}, lambda url: (
            json.dumps(documents[url]).encode(), url, 1), checkpoint)
        self.assertEqual(len(courses), 1)
        self.assertEqual(checkpoint[ident], PARSER_REVISION + ":same")
        self.assertEqual(status["parserRevision"], PARSER_REVISION)

    def test_public_lesson_detail_supplies_explicit_media(self):
        from smartedu import collect, BASE
        ident, lesson_id = "detail-course", "detail-lesson"
        shard = BASE + "/catalog.json"
        lesson_shard = BASE + "/lessons.json"
        raw = {"id": ident, "title": "Catalog", "status": "ONLINE",
               "tag_list": [{"tag_dimension_id": "zxxxd", "tag_name": "小学"}]}
        video = {"resource_type_code": "micro_lesson_video", "ti_items": []}
        documents = {
            BASE + "/ndrs/national_lesson/teachingmaterials/version/data_version.json": {"urls": [shard]},
            shard: [raw],
            BASE + f"/ndrs/national_lesson/teachingmaterials/{ident}/resources/parts.json": [lesson_shard],
            BASE + f"/ndrv2/national_lesson/trees/{ident}.json": [],
            lesson_shard: [{"id": lesson_id, "title": "Lesson", "status": "ONLINE",
                            "relations": {"national_course_resource": [video]}}],
            BASE + f"/ndrv2/national_lesson/resources/details/{lesson_id}.json": {
                "relations": {"national_course_resource": [{
                    **video, "ti_items": [{"ti_storages": ["https://example.org/public.mp4"]}]}]}},
        }
        fetch = lambda url: (json.dumps(documents[url]).encode(), url, 1)
        courses, _ = collect({"batchSize": 1}, fetch)
        self.assertEqual(courses[0]["lessons"][0]["candidates"][0]["url"],
                         "https://example.org/public.mp4")
        checkpoint = {}
        courses, _ = collect({"batchSize": 1, "detailRequestsPerCourse": 0}, fetch, checkpoint)
        self.assertNotIn(ident, checkpoint)
        self.assertIn(ident, checkpoint["_attempts"])
        self.assertIn("deferred", courses[0]["lessons"][0]["discoveryErrors"][0])
        checkpoint = {}
        def unavailable_detail(url):
            if "/resources/details/" in url:
                raise TimeoutError("detail timed out")
            return fetch(url)
        courses, _ = collect({"batchSize": 1}, unavailable_detail, checkpoint)
        self.assertNotIn(ident, checkpoint)
        self.assertIn("detail timed out", courses[0]["lessons"][0]["discoveryErrors"][0])
        self.assertEqual(module.failure_code(["Public lesson detail: timed out"], 0),
                         "detail-timeout")

    def test_failed_course_does_not_starve_untouched_course(self):
        from smartedu import collect, BASE
        shard = BASE + "/catalog.json"
        rows = [{"id": ident, "title": ident, "status": "ONLINE",
                 "tag_list": [{"tag_dimension_id": "zxxxd", "tag_name": "小学"}]}
                for ident in ("a", "b")]
        documents = {
            BASE + "/ndrs/national_lesson/teachingmaterials/version/data_version.json": {"urls": [shard]},
            shard: rows,
        }
        requested = []
        def fetch(url):
            if url not in documents:
                requested.append(url)
                raise TimeoutError("unavailable")
            return json.dumps(documents[url]).encode(), url, 1
        checkpoint = {}
        collect({"batchSize": 1}, fetch, checkpoint)
        collect({"batchSize": 1}, fetch, checkpoint)
        self.assertIn("/b/", requested[0])
        self.assertTrue(any("/a/" in url for url in requested[1:]))


if __name__ == "__main__":
    unittest.main()
