import importlib.util
import json
import subprocess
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
    def test_inventory_discovery_and_playable_delta_can_publish_together(self):
        with tempfile.TemporaryDirectory() as root:
            output = Path(root)
            media = {"url": "https://example.org/video.mp4", "latencyMs": 1,
                     "verification": "bounded-video-frame",
                     "checkedAt": module.now().isoformat(),
                     "validUntil": (module.now() + dt.timedelta(hours=1)).isoformat()}
            config = {"courses": [self.course()],
                      "sourceInventory": {"enabled": True, "maxSourcesPerRun": 1}}
            with patch.object(module, "probe", return_value=media), \
                    patch.object(module, "fetch",
                                 return_value=(b"<html></html>", "https://example.org/", 1)):
                self.assertEqual(module.publish(config, output), 1)
            delta = json.loads((output / "playable-delta.json").read_text(encoding="utf-8"))
            self.assertEqual(len(delta["added"]), 1)

    def test_snapshot_rejects_outside_and_missing_directory(self):
        from pipeline import document, validate
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            with self.assertRaises(ValueError):
                document(root, "../outside.json")
            module.atomic(root / "education.json",
                          {"courses": [], "directory": "../outside.json"})
            with self.assertRaises(ValueError):
                validate(root)
            module.atomic(root / "education.json",
                          {"courses": [], "directory": "directories/missing.json"})
            with self.assertRaises(FileNotFoundError):
                validate(root)

    def test_expired_prior_media_is_recorded_as_removed_not_new(self):
        from playable_catalog import inventory, difference
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            media = {"url": "https://example.org/video.mp4",
                     "verification": "bounded-video-frame",
                     "checkedAt": (module.now() - dt.timedelta(hours=2)).isoformat(),
                     "validUntil": (module.now() - dt.timedelta(hours=1)).isoformat()}
            module.atomic(root / "lessons" / "old.json",
                          {"lessons": [{"id": "one", "title": "Old", "media": [media]}]})
            courses = [{"id": "course", "lessonsUrl": "lessons/old.json"}]
            before = inventory(courses, root, module._media_is_fresh, include_expired=True)
            after = inventory(courses, root, module._media_is_fresh)
            delta = difference(before, after)
            self.assertEqual(len(delta["removed"]), 1)
            self.assertEqual(delta["added"], [])

    def test_pipeline_migrates_legacy_state_and_removes_public_diagnostics(self):
        from pipeline import run
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            output, runtime = root / "public", root / "runtime"
            media = {"url": "https://example.org/video.mp4", "latencyMs": 1,
                     "verification": "bounded-video-frame",
                     "checkedAt": module.now().isoformat(),
                     "validUntil": (module.now() + dt.timedelta(hours=1)).isoformat()}
            with patch.object(module, "probe", return_value=media):
                module.publish({"courses": [self.course()]}, output)
            with patch("update.probe", return_value=media):
                run({"courses": [self.course()]}, output, runtime)
            self.assertTrue((runtime / "migration-backup" / "catalog-state.json").exists())
            self.assertFalse((output / "catalog-state.json").exists())
            for path in output.rglob("*.json"):
                payload = json.loads(path.read_text(encoding="utf-8"))
                self.assertNotIn("curriculum", payload)
                for lesson in payload.get("lessons", []):
                    self.assertNotIn("probeErrors", lesson)

    def test_pipeline_keeps_runtime_private_and_retains_snapshot_on_failure(self):
        from pipeline import run, validate
        with tempfile.TemporaryDirectory() as root:
            output, runtime = Path(root) / "public", Path(root) / "runtime"
            media = {"url": "https://example.org/video.mp4", "latencyMs": 1,
                     "verification": "bounded-video-frame",
                     "checkedAt": module.now().isoformat(),
                     "validUntil": (module.now() + dt.timedelta(hours=1)).isoformat()}
            with patch("update.probe", return_value=media):
                # pipeline imports the ordinary update module, not this test's alias.
                self.assertEqual(run({"courses": [self.course()]}, output, runtime), 1)
            index = validate(output)
            self.assertTrue((output / index["directory"]).is_file())
            self.assertEqual(len(index["courses"]), 1)
            self.assertTrue((runtime / "collector" / "catalog-state.json").exists())
            self.assertFalse((output / "catalog-state.json").exists())
            self.assertFalse((output / "status.json").exists())
            previous = (output / "education.json").read_bytes()
            with patch("pipeline.publish", side_effect=ValueError("failed")):
                with self.assertRaises(ValueError):
                    run({}, output, runtime)
            self.assertEqual(previous, (output / "education.json").read_bytes())
            with self.assertRaises(ValueError):
                run({}, output, output / "runtime")

    def test_textbook_rebuild_initializes_without_local_index(self):
        from textbook_task import rebuild, BASE
        ident = "00000000-0000-0000-0000-000000000001"
        shard = BASE + "/catalog.json"
        rows = [{"id": ident, "title": "Book", "status": "ONLINE",
                 "update_time": "one",
                 "tag_list": [{"tag_dimension_id": "zxxxd", "tag_name": "小学"}]}]
        def transport(url):
            return json.dumps({"urls": [shard]} if url.endswith("data_version.json")
                              else rows).encode(), url, 1
        calls = []
        def collector(course, evidence, refresh, fetch):
            calls.append(course["id"])
            return {**course, "lessons": [{"id": "chapter", "title": "One"}]}
        with tempfile.TemporaryDirectory() as root:
            runtime = Path(root)
            report = rebuild(runtime, transport=transport, collector=collector)
            self.assertEqual(report["completedThisRun"], 1)
            self.assertTrue((runtime / "audit" / "textbook-baseline.json").exists())
            self.assertEqual(rebuild(runtime, transport=transport,
                                     collector=collector)["selected"], 0)
            self.assertEqual(len(calls), 1)

    def test_textbook_catalog_read_retries_transient_timeout(self):
        from textbook_task import enumerate_books, BASE
        shard = BASE + "/catalog.json"
        row = {"id": "00000000-0000-0000-0000-000000000001",
               "title": "Book", "status": "ONLINE",
               "tag_list": [{"tag_dimension_id": "zxxxd", "tag_name": "小学"}]}
        calls = {}
        def transport(url):
            calls[url] = calls.get(url, 0) + 1
            if calls[url] == 1:
                raise TimeoutError("temporary timeout")
            return json.dumps({"urls": [shard]} if url.endswith("data_version.json")
                              else [row]).encode(), url, 1
        with patch("textbook_task.time.sleep"):
            books = enumerate_books(transport)
        self.assertEqual(len(books), 1)
        self.assertEqual(calls[shard], 2)

    def test_textbook_bundle_requires_all_shards_and_rejects_duplicate_resources(self):
        from record_textbook import record_bundle
        course = {**self.course(), "id": "smartedu:book"}
        tree = [{"id": "chapter", "title": "Lesson", "tree_id": "book"}]
        root = "https://s-file-1.ykt.cbern.com.cn/zxx/"
        tree_url = root + "ndrv2/national_lesson/trees/book.json"
        prefix = root + "ndrs/national_lesson/teachingmaterials/book/resources/"
        urls = [prefix + "one.json", prefix + "two.json"]
        resource = {"id": "r1", "status": "ONLINE", "teachmeterial_ids": ["book"],
                    "chapter_ids": ["chapter"], "relations": {"course_resource": [
                        {"resource_type_code": "micro_lesson_video"}]}}
        shards = [{"url": urls[0], "sha256": "a" * 64, "resources": [resource]},
                  {"url": urls[1], "sha256": "b" * 64,
                   "resources": [{**resource, "id": "r2"}]}]
        def bundle(parts=shards):
            return record_bundle(course, tree, tree_url, "c" * 64,
                                 prefix + "parts.json", "d" * 64, urls, parts)
        book = bundle()
        self.assertEqual(len(book["lessons"][0]["resourceRefs"]), 2)
        self.assertEqual(len(book["resourceEvidence"]), 2)
        self.assertNotIn("resourceEvidenceUrl", book)
        with self.assertRaises(ValueError):
            bundle(shards[:1])
        with self.assertRaises(ValueError):
            bundle([shards[0], {**shards[1], "resources": [resource]}])
        audio = {"id": "audio", "status": "ONLINE", "teachmeterial_ids": [],
                 "relations": {}, "resource_type_code": "listening"}
        mixed = [shards[0], {**shards[1], "resources": [audio]}]
        self.assertEqual(len(bundle(mixed)["lessons"][0]["resourceRefs"]), 1)
        with self.assertRaises(ValueError):
            bundle([shards[0], {**shards[1], "resources": [
                {**resource, "id": "foreign", "teachmeterial_ids": []}]}])

    def test_textbook_evidence_uses_only_explicit_leaf_resource_relations(self):
        from record_textbook import record
        book = {**self.course(), "id": "smartedu:book"}
        tree = [{"id": "parent", "title": "Chapter", "tree_id": "book",
                 "child_nodes": [
                     {"id": "a", "title": "Lesson", "tree_id": "book"},
                     {"id": "b", "title": "Lesson", "tree_id": "book"}]}]
        resource = {"id": "r", "status": "ONLINE", "teachmeterial_ids": ["book"],
                    "chapter_ids": ["parent", "a"],
                    "relations": {"national_course_resource": [
                        {"resource_type_code": "micro_lesson_video"}]}}
        tree_url = "https://s-file-1.ykt.cbern.com.cn/zxx/ndrv2/national_lesson/trees/book.json"
        resources_url = ("https://s-file-1.ykt.cbern.com.cn/zxx/ndrs/"
                         "national_lesson/teachingmaterials/book/resources/part_100.json")
        result = record(book, tree, [resource], tree_url, resources_url,
                        {"tree": "a" * 64, "resources": "b" * 64})
        self.assertEqual(len(result["lessons"]), 2)
        self.assertEqual(result["lessons"][0]["resourceRefs"],
                         [{"course": "smartedu:book", "lesson": "r"}])
        self.assertEqual(result["lessons"][1]["resourceRefs"], [])
        self.assertNotIn("schoolYear", result)
        for bad in ([resource, resource],
                    [{**resource, "teachmeterial_ids": ["other"]}]):
            with self.assertRaises(ValueError):
                record(book, tree, bad, tree_url, resources_url,
                       {"tree": "a" * 64, "resources": "b" * 64})
        quarantined = record(
            book, tree, [resource, {**resource, "id": "bad",
                                  "chapter_ids": ["a", "other"]}],
            tree_url, resources_url, {"tree": "a" * 64, "resources": "b" * 64})
        self.assertEqual(quarantined["lessons"][0]["resourceRefs"],
                         [{"course": "smartedu:book", "lesson": "r"}])
        self.assertEqual(quarantined["rejectedResources"], [{
            "id": "bad", "reason": "foreign-curriculum-node",
            "chapterIds": ["a", "other"], "foreignChapterIds": ["other"]}])
        with self.assertRaises(ValueError):
            record(book, tree, [resource], tree_url.replace("book.json", "other.json"),
                   resources_url, {"tree": "a" * 64, "resources": "b" * 64})

    def test_absent_baseline_courses_remain_explicit_unmatched_denominator(self):
        from coverage_audit import summarize
        book = {"id": "book", "evidenceUrl": "https://example.org/book",
                "courseIds": ["not-yet-collected"],
                "lessons": [{"id": "chapter", "title": "Chapter", "resourceRefs": [
                    {"course": "not-yet-collected", "lesson": "one"}]}]}
        with self.assertRaises(ValueError):
            summarize([], {}, {"textbooks": [book]})
        result = summarize([], {}, {"textbooks": [book]}, allow_absent_courses=True)
        self.assertEqual(result["expectedLessons"], 1)
        self.assertEqual(result["matchedLessons"], 0)
        self.assertEqual(result["coverageRatio"], 0)
        self.assertEqual(result["absentBaselineCourses"], ["not-yet-collected"])
        self.assertTrue(any(gap.get("textbook") == "book" for gap in result["gaps"]))

    def test_remote_mapped_directory_flows_through_publisher(self):
        course = {**self.course(), "lessons": [],
                  "lessonsSource": "https://example.org/directory.json",
                  "lessonMapping": {"lessonsPath": "data.rows",
                                    "lessonFields": {"id": "key", "title": "name",
                                                     "chapterIds": "chapters"},
                                    "mediaPath": "streams"}}
        document = {"data": {"rows": [{
            "key": "remote", "name": "Remote lesson", "chapters": ["chapter"],
            "streams": {"videoUrl": "https://example.org/full.mp4"}}]}}
        verified = {"url": "https://example.org/full.mp4", "latencyMs": 5,
                    "checkedAt": module.now().isoformat(),
                    "validUntil": (module.now() + dt.timedelta(hours=1)).isoformat(),
                    "verification": "bounded-video-frame"}
        with tempfile.TemporaryDirectory() as temporary, \
                patch.object(module, "fetch", return_value=(
                    json.dumps(document).encode(), course["lessonsSource"], 1)), \
                patch.object(module, "probe", return_value=verified):
            output = Path(temporary)
            module.publish({"courses": [course]}, output)
            index = json.loads((output / "education.json").read_text(encoding="utf-8"))
            row = index["courses"][0]
            self.assertEqual(row["playableCount"], 1)
            lessons = json.loads((output / row["lessonsUrl"]).read_text(
                encoding="utf-8"))["lessons"]
            self.assertEqual(lessons[0]["id"], "remote")
            self.assertEqual(lessons[0]["chapterIds"], ["chapter"])

    def test_embedded_course_json_uses_explicit_mapping(self):
        from discovery import collect
        course = {"id": "book", "title": "Math", "grade": "初一",
                  "subject": "数学", "edition": "人教版", "term": "上册",
                  "lessons": [{"id": "one", "title": "Lesson",
                               "chapters": ["chapter"], "order": 3,
                               "media": {"videoUrl": "https://example.org/a.mp4"}}]}
        document = json.dumps({"courses": [course]}, ensure_ascii=False)
        body = ('<script type="application/json">' + document + '</script>').encode()
        mapping = {"fields": {key: key for key in (
            "id", "title", "grade", "subject", "edition", "term")},
            "lessonFields": {"id": "id", "title": "title",
                             "chapterIds": "chapters", "lessonOrder": "order"}}
        courses, report = collect({"sources": [{
            "id": "embedded", "seeds": ["https://example.org/catalog"],
            "embeddedJson": [{"courseMapping": mapping}], "maxPages": 1}]},
            lambda url: (body, url, 1))
        self.assertEqual(courses[0]["id"], "embedded:book")
        self.assertEqual(courses[0]["lessons"][0]["chapterIds"], ["chapter"])
        self.assertEqual(courses[0]["lessons"][0]["lessonOrder"], 3)
        self.assertEqual(report["sources"][0]["courses"], 1)

    def test_cctv_catalog_detail_selection_rotates(self):
        from cctv_education import discover_albums
        state = {}
        visited = []
        def fetch(url):
            if url == "https://edu.cctv.com/catalog":
                body = ('<a href="/2024/01/01/VIDEa.shtml">同上一堂课 数学</a>'
                        '<a href="/2024/01/01/VIDEb.shtml">同上一堂课 语文</a>')
            else:
                visited.append(url)
                body = 'var videotvCodes = "VIDAa";'
            return body.encode(), url, 1
        for _ in range(2):
            discover_albums(["https://edu.cctv.com/catalog"], fetch, 1, state)
        self.assertEqual(len(set(visited)), 2)

    def test_canonical_remote_lessons_preserve_probe_policy_and_chapter_ids(self):
        from discovery import collect_lessons
        lesson = {"id": "one", "title": "Lesson", "chapterIds": ["chapter"],
                  "candidates": [{"url": "https://example.org/full.mp4",
                                  "allowFullFileProbe": True}]}
        lessons = collect_lessons("https://example.org/lessons", None,
            lambda url: (json.dumps({"lessons": [lesson]}).encode(), url, 1))
        self.assertEqual(lessons[0]["chapterIds"], ["chapter"])
        self.assertTrue(lessons[0]["candidates"][0]["allowFullFileProbe"])

    def test_coverage_keeps_distinct_volumes_and_modules(self):
        from coverage_audit import summarize
        base = {"grade": "高一", "subject": "数学", "edition": "人教版", "term": "上册"}
        courses = [{**base, "id": "one", "volume": "必修一", "module": "集合"},
                   {**base, "id": "two", "volume": "必修二", "module": "几何"}]
        report = summarize(courses, {}, {})
        self.assertEqual(len(report["classificationCells"]), 2)
        self.assertEqual({cell["volume"] for cell in report["classificationCells"]},
                         {"必修一", "必修二"})

    def test_cctv_bounded_album_selection_rotates_between_runs(self):
        from cctv_education import collect, ALBUMS
        state = {}

        def fetch(url):
            if url.startswith(ALBUMS):
                data = {"data": {"total": 2, "list": [
                    {"id": "VIDAa", "title": "同上一堂课 数学"},
                    {"id": "VIDAb", "title": "同上一堂课 语文"}]}}
            else:
                data = {"data": {"total": 0, "list": []}}
            return json.dumps(data).encode(), url, 1

        options = {"pages": ["PAGEtest"], "maxAlbums": 1}
        _, first = collect(options, fetch, state)
        _, second = collect(options, fetch, state)
        self.assertEqual(first["selectedAlbumIds"], ["VIDAa"])
        self.assertEqual(second["selectedAlbumIds"], ["VIDAb"])
        self.assertTrue(first["albumLimitTruncated"])

    def test_remote_lesson_mapping_pagination_and_scope(self):
        from discovery import collect_lessons, mapped_catalog, resolve_course_links
        mapping = {"id": "sample", "fields": {key: key for key in (
            "id", "title", "grade", "subject", "edition", "term", "lessonsSource")},
            "remoteLessonsPath": "data.rows",
            "lessonFields": {"id": "key", "title": "name", "sourceUrl": "page"},
            "mediaPath": "streams",
            "lessonPagination": {"nextPath": "next", "maxPages": 2}}
        book = {"id": "book", "title": "Math", "grade": "初一", "subject": "数学",
                "edition": "人教版", "term": "上册", "lessonsSource": "lessons.json"}
        course = mapped_catalog({"courses": [book]}, mapping)[0]
        resolve_course_links(course, "https://example.org/catalog/index.json")
        self.assertEqual(course["lessonsSource"], "https://example.org/catalog/lessons.json")
        visited = []

        def fetch(url):
            visited.append(url)
            number = len(visited)
            document = {"data": {"rows": [{
                "key": str(number), "name": "Lesson", "page": "lesson.html",
                "streams": {"videoUrl": "https://example.org/video.mp4"}}]},
                "next": "next.json" if number == 1 else ""}
            return json.dumps(document).encode(), url, 1

        lessons = collect_lessons(course["lessonsSource"], course["lessonMapping"], fetch)
        self.assertEqual([row["lessonOrder"] for row in lessons], [0, 1])
        self.assertEqual(lessons[0]["sourceUrl"], "https://example.org/catalog/lesson.html")
        visited.clear()
        with self.assertRaises(ValueError):
            collect_lessons(course["lessonsSource"], {**course["lessonMapping"],
                "pagination": {"nextPath": "next", "maxPages": 1}}, fetch)
        with self.assertRaises(ValueError):
            collect_lessons(course["lessonsSource"], course["lessonMapping"],
                            lambda url: (b'{"data":{"rows":[]}}',
                                         "https://other.org/lessons", 1))
        with self.assertRaises(ValueError):
            mapped_catalog({"courses": [book]}, {**mapping, "remoteLessonsPath": []})

    def test_cctv_explicit_complete_alternatives_exclude_chapter_segments(self):
        from cctv_education import public_streams
        document = {"hls_url": "https://example.org/main.m3u8",
                    "video": {"chapters": [{"url": "https://example.org/full.mp4"}],
                              "chapters2": [{"url": "https://example.org/first.mp4"},
                                            {"url": "https://example.org/second.mp4"}]}}
        rows = public_streams(document, "a" * 32)
        self.assertEqual([row["url"] for row in rows],
                         ["https://example.org/main.m3u8", "https://example.org/full.mp4"])
        self.assertEqual(rows[0]["resolver"], "cctv-public")
        self.assertNotIn("resolver", rows[1])
        self.assertEqual(public_streams({**document, "requiresLogin": True}, "a" * 32), [])

    def test_mapped_media_keeps_explicit_resolver_identity(self):
        from media import candidates
        row = {"url": "https://example.org/a.m3u8",
               "resolver": "cctv-public", "resourceId": "a" * 32}
        self.assertEqual(candidates(row)[0]["resourceId"], row["resourceId"])

    def test_registry_passes_explicit_collector_settings_without_mutating_inventory(self):
        from source_registry import discovery_config, prepare
        settings = {"maxPages": 5, "jsonCatalogs": [{
            "url": "https://example.org/catalog",
            "courseMapping": {"coursesPath": "books"}}]}
        source = {"id": "sample", "name": "Sample",
                  "url": "https://example.org/", "discovery": True,
                  "collector": settings}
        registry = {"sources": [source], "regions": [], "evidence": {}}
        rows, _ = prepare({"maxSourcesPerRun": 1}, registry=registry)
        self.assertEqual(rows[0]["maxPages"], 5)
        self.assertEqual(rows[0]["jsonCatalogs"], settings["jsonCatalogs"])
        rows[0]["jsonCatalogs"][0]["courseMapping"]["coursesPath"] = "changed"
        self.assertEqual(settings["jsonCatalogs"][0]["courseMapping"]["coursesPath"], "books")
        for invalid in ([], {"unknown": True},
                        {"jsonCatalogs": [{"url": "https://example.org/?token=private"}]}):
            with self.assertRaises(ValueError):
                discovery_config({**source, "collector": invalid})

    def test_json_discovery_maps_courses_and_paginates_without_page_links(self):
        from discovery import collect
        mapping = {"coursesPath": "books",
                   "fields": {key: key for key in (
                       "id", "title", "grade", "subject", "edition", "term")},
                   "lessonFields": {"id": "id", "title": "title"}}
        source = {"id": "public-course", "allowedHosts": ["example.org"],
                  "maxPages": 3, "jsonCatalogs": [{
                      "url": "https://example.org/catalog", "courseMapping": mapping,
                      "pagination": {"parameter": "page", "maxPages": 3}}]}
        visited = []

        def fetch(url):
            visited.append(url)
            page = int(dict(urllib.parse.parse_qsl(
                urllib.parse.urlsplit(url).query))["page"])
            rows = [] if page == 3 else [{
                "id": str(page), "title": "Math", "grade": "初一",
                "subject": "数学", "edition": "人教版", "term": "上册",
                "lessons": [{"id": "lesson", "title": "First",
                             "media": {"videoUrl": "https://example.org/video.mp4"}}]}]
            return json.dumps({"books": rows}).encode(), url, 1

        courses, report = collect({"sources": [source]}, fetch)
        self.assertEqual(len(visited), 3)
        self.assertEqual([course["id"] for course in courses],
                         ["public-course:1", "public-course:2"])
        self.assertEqual(report["sources"][0]["courses"], 2)
        self.assertFalse(report["sources"][0]["paginationTruncated"])
        self.assertEqual(report["sources"][0]["errors"], [])

    def test_resource_backfill_preserves_other_lesson_progress(self):
        from scheduling import activate_backfill
        state = {"a": "revision", "_details": {"a": {
            "revision": "revision", "done": ["missing", "other"],
            "outcomes": {"missing": "no-public-media", "other": "protected"},
            "attempts": {"missing": 8, "other": 3}}}}
        jobs = [{"course": "smartedu:a", "resourceLesson": "missing",
                 "action": "recollect-public-course-detail"}]
        activate_backfill(state, jobs, 1)
        self.assertNotIn("a", state)
        details = state["_details"]["a"]
        self.assertEqual(details["done"], ["other"])
        self.assertEqual(details["outcomes"], {"other": "protected"})
        self.assertEqual(details["attempts"], {"other": 3})
        self.assertEqual(details["revision"], "revision")

    def test_unavailable_lessons_generate_scoped_backfill_with_public_evidence(self):
        from coverage_audit import summarize, backfill_jobs
        course = {"id": "smartedu:a", "grade": "七年级",
                  "curriculumEvidence": "https://example.org/tree"}
        documents = {"smartedu:a": [
            {"id": "missing", "title": "Missing", "media": []},
            {"id": "available", "title": "Available",
             "media": [{"url": "https://example.org/video.mp4"}]}]}
        audit = summarize([course], documents, {})
        jobs = backfill_jobs([course], audit)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["resourceLesson"], "missing")
        self.assertEqual(jobs[0]["evidenceUrl"], course["curriculumEvidence"])
        self.assertNotIn("media", jobs[0])
        del course["curriculumEvidence"]
        self.assertEqual(backfill_jobs(
            [course], summarize([course], documents, {})), [])

    def test_mapped_catalog_pagination_is_scoped_bounded_and_reports_failures(self):
        from discovery import collect_catalog
        mapping = {"id": "public-source", "url": "https://example.org/catalog",
                   "fields": {key: key for key in (
                       "id", "title", "grade", "subject", "edition", "term")},
                   "lessonFields": {"id": "id", "title": "title"},
                   "pagination": {"nextPath": "next", "maxPages": 2}}
        course = {"id": "one", "title": "Math", "grade": "七年级",
                  "subject": "数学", "edition": "人教版", "term": "上册",
                  "lessons": [{"id": "public", "title": "Public",
                               "media": {"videoUrl": "https://example.org/a.mp4"}},
                              {"id": "locked", "title": "Locked", "encrypted": True}]}
        pages = {"https://example.org/catalog": {
                    "courses": [course], "next": "/page2"},
                 "https://example.org/page2": {
                    "courses": [{**course, "id": "two"}]}}
        requested = []

        def fetch(url):
            requested.append(url)
            return json.dumps(pages[url]).encode(), url, {}

        rows, report = collect_catalog(mapping, fetch)
        self.assertTrue(report["complete"])
        self.assertEqual(report["pages"], 2)
        self.assertEqual([row["id"] for row in rows],
                         ["public-source:one", "public-source:two"])
        self.assertEqual(len(rows[0]["lessons"]), 1)
        rows, report = collect_catalog(
            {**mapping, "pagination": {"nextPath": "next", "maxPages": 1}}, fetch)
        self.assertTrue(report["budgetExhausted"])
        self.assertFalse(report["complete"])
        pages["https://example.org/catalog"]["next"] = "https://other.org/page"
        requested.clear()
        rows, report = collect_catalog(mapping, fetch)
        self.assertFalse(report["complete"])
        self.assertEqual(len(requested), 1)
        self.assertEqual(report["errors"][0]["type"], "ValueError")
        pages["https://example.org/catalog"]["next"] = "/catalog"
        _, report = collect_catalog(mapping, fetch)
        self.assertEqual(report["errors"][0]["type"], "PaginationCycle")
        pages["https://example.org/catalog"]["next"] = "/page2"
        pages["https://example.org/page2"]["courses"] = [course]
        rows, report = collect_catalog(mapping, fetch)
        self.assertFalse(report["complete"])
        self.assertEqual(len(rows), 1)

    def test_school_year_requires_consecutive_label_and_public_evidence(self):
        module.validate_school_year("2026-2027", "https://example.org/assignment")
        for value, evidence in (
                ("2026", "https://example.org/assignment"),
                ("2026-2028", "https://example.org/assignment"),
                ("2026-2027", "note only"),
                ("2026-2027", "https://example.org/assignment?token=private")):
            with self.assertRaises(ValueError):
                module.validate_school_year(value, evidence)

    def test_backfill_execution_is_bounded_rotating_and_keeps_pending_progress(self):
        from scheduling import activate_backfill
        state = {"a": "revision", "b": "revision",
                 "_details": {"a": {"done": ["one"]}, "b": {"done": ["two"]},
                              "pending": {"done": ["three"]}}}
        jobs = [{"course": course, "action": "recollect-public-course-detail"}
                for course in ("smartedu:a", "smartedu:a", "smartedu:b", "cctv:one")]
        result = activate_backfill(state, jobs, 1)
        self.assertEqual(result["reopenedCourses"], ["smartedu:a"])
        self.assertEqual(result["unsupportedCourses"], ["cctv:one"])
        self.assertNotIn("a", state)
        self.assertNotIn("a", state["_details"])
        self.assertEqual(state["_details"]["pending"]["done"], ["three"])
        state["a"] = "revision"
        result = activate_backfill(state, jobs, 1)
        self.assertEqual(result["reopenedCourses"], ["smartedu:b"])
        before = json.loads(json.dumps(state))
        self.assertEqual(activate_backfill(state, jobs, 0)["reopenedCourses"], [])
        self.assertEqual(state, before)

    def test_mapped_public_catalog_preserves_classification_and_filters_access(self):
        from discovery import mapped_catalog
        mapping = {"id": "public-source", "coursesPath": "data.books",
                   "fields": {key: key for key in ("id", "title", "grade", "subject", "edition", "term")},
                   "lessonsPath": "units",
                   "lessonFields": {"id": "key", "title": "name"},
                   "mediaPath": "streams"}
        book = {"id": "book", "title": "Math", "grade": "初一", "subject": "数学",
                "edition": "人教版", "term": "上册", "units": [
                    {"key": "one", "name": "First", "streams": {"videoUrl": "https://example.org/a.mp4"}},
                    {"key": "two", "name": "Restricted", "requiresLogin": True, "streams": []}]}
        rows = mapped_catalog({"data": {"books": [book]}}, mapping)
        self.assertEqual(rows[0]["id"], "public-source:book")
        self.assertEqual(rows[0]["grade"], "七年级")
        self.assertEqual(len(rows[0]["lessons"]), 1)
        self.assertEqual(rows[0]["lessons"][0]["candidates"][0]["url"], "https://example.org/a.mp4")
        self.assertEqual(mapped_catalog({"requiresLogin": True}, mapping), [])
        self.assertEqual(mapped_catalog({"encrypted": True}, mapping), [])
        self.assertEqual(mapped_catalog(
            {"data": {"books": [{**book, "encrypted": True}]}}, mapping), [])
        for invalid in (None, {**mapping, "coursesPath": []},
                        {**mapping, "fields": []},
                        {**mapping, "lessonFields": {"id": 1}}):
            with self.assertRaises(ValueError):
                mapped_catalog({"data": {"books": [book]}}, invalid)
        with self.assertRaises(ValueError):
            mapped_catalog({"data": {"books": [{**book, "grade": ""}]}}, mapping)
        with self.assertRaises(ValueError):
            mapped_catalog({"data": {"books": [book, book]}}, mapping)

    def test_baseline_audit_checks_integrity_and_reference_time(self):
        from baseline_audit import audit
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            index = root / "education.json"
            lesson = root / "lesson.json"
            lesson.write_text(json.dumps({"lessons": [
                {"id": "one", "media": [{"url": "https://example.org/video.mp4",
                 "checkedAt": "2026-12-16T00:00:00+00:00",
                 "validUntil": "2026-12-18T00:00:00+00:00",
                 "verification": "bounded-video-frame"}]}]}),
                encoding="utf-8")
            catalog = {"generatedAt": "2026-12-16T00:00:00+00:00",
                       "courses": [{"id": "course", "lessonsUrl": "lesson.json"}]}
            index.write_text(json.dumps(catalog), encoding="utf-8")
            reference = dt.datetime(2026, 12, 17, tzinfo=dt.timezone.utc)
            report = audit(index, reference)
            self.assertEqual(report["status"], "passed")
            self.assertEqual(report["publishedMediaAssociations"], 1)
            self.assertEqual(report["readableCourseReferences"], 1)
            self.assertEqual(report["readableLessonDocuments"], 1)
            self.assertEqual(report["freshVerifiedMediaReferences"], 1)
            self.assertEqual(report["integrityStatus"], "passed")
            self.assertEqual(report["temporalStatus"], "passed")
            self.assertEqual(report["coverageStatus"], "not-certified")
            self.assertIsNotNone(report["coverage"])
            catalog["generatedAt"] = "2026-12-29T00:00:00+00:00"
            catalog["courses"].extend([
                {"id": "missing", "lessonsUrl": "missing.json"},
                {"id": "outside", "lessonsUrl": "../outside.json"}])
            index.write_text(json.dumps(catalog), encoding="utf-8")
            report = audit(index, reference)
            self.assertEqual(report["status"], "failed")
            self.assertEqual(report["integrityStatus"], "failed")
            self.assertEqual(report["temporalStatus"], "failed")
            self.assertEqual({issue["reason"] for issue in report["issues"]}, {
                "snapshot-time-after-reference", "outside-snapshot",
                "unreadable-or-invalid-lesson-document"})

    def test_baseline_separates_reference_counts_from_unique_media(self):
        from baseline_audit import audit
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "lesson.json").write_text(json.dumps({"lessons": [
                {"id": "one", "media": [{
                    "url": "https://example.org/video.mp4",
                    "checkedAt": "2026-12-18T00:00:00Z",
                    "validUntil": "2026-12-20T00:00:00Z",
                    "verification": "bounded-video-frame"}]}]}), encoding="utf-8")
            index = root / "education.json"
            index.write_text(json.dumps({
                "generatedAt": "2026-12-18T00:00:00Z",
                "courses": [
                    {"id": "a", "lessonsUrl": "lesson.json", "source": "public"},
                    {"id": "b", "lessonsUrl": "lesson.json", "source": "public"}
                ]}), encoding="utf-8")
            report = audit(index, dt.datetime(2026, 12, 17, tzinfo=dt.timezone.utc))
            self.assertEqual(report["integrityStatus"], "passed")
            self.assertEqual(report["temporalStatus"], "failed")
            self.assertEqual(report["publishedMediaAssociations"], 2)
            self.assertEqual(report["readableLessonDocuments"], 1)
            self.assertEqual(report["coverage"]["sources"]["public"]["uniquePlayableVideos"], 1)
            self.assertEqual(report["freshVerifiedMediaReferences"], 0)
            invalid = audit(index, dt.datetime(2026, 12, 19, tzinfo=dt.timezone.utc),
                            {"textbooks": [{"id": "unsubstantiated"}]})
            self.assertEqual(invalid["status"], "failed")
            self.assertIsNotNone(invalid["coverageError"])

    def test_baseline_rejects_stale_media_and_incorrect_counts(self):
        from baseline_audit import audit
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "lesson.json").write_text(json.dumps({"lessons": [
                {"id": "expired", "media": [{"checkedAt": "2026-12-15T00:00:00Z",
                                              "validUntil": "2026-12-16T00:00:00Z"}]},
                {"id": "invalid", "media": [{"validUntil": "invalid"}]},
                {"id": "unverified", "media": [{"checkedAt": "2026-12-16T00:00:00Z",
                                                 "validUntil": "2026-12-18T00:00:00Z"}]},
                {"id": "future", "media": [{"checkedAt": "2026-12-18T00:00:00Z",
                                             "validUntil": "2026-12-19T00:00:00Z",
                                             "verification": "bounded-video-frame"}]}
            ]}), encoding="utf-8")
            index = root / "education.json"
            index.write_text(json.dumps({"generatedAt": "2026-12-16T00:00:00Z",
                "courses": [{"id": "course", "lessonsUrl": "lesson.json",
                             "playableCount": 9, "lessonCount": 9}]}), encoding="utf-8")
            report = audit(index, dt.datetime(2026, 12, 17, tzinfo=dt.timezone.utc))
            self.assertEqual(report["status"], "failed")
            self.assertEqual(report["freshVerifiedMediaReferences"], 0)
            self.assertEqual({row["reason"] for row in report["issues"]}, {
                "playable-count-mismatch", "lesson-count-mismatch",
                "media-verification-expired", "invalid-media-verification-time",
                "media-verification-missing", "media-verification-after-reference"})

    def test_dynamic_catalog_follows_shards_with_encoded_metadata_ids(self):
        from discovery import collect
        calls = []
        def fetch(url):
            calls.append(url)
            return ((b'{"urls":["https://example.org/shard"]}' if url.endswith("/version")
                    else b'[{"id":"book/one"},{"id":"private","requiresLogin":true}]'), url, 1)
        source = {"id": "layered", "allowedHosts": ["example.org"], "maxPages": 3,
                  "jsonCatalogs": [{"url": "https://example.org/version", "itemsPath": "urls",
                                   "nextCatalog": {"itemsPath": "", "urlPath": "id",
                                                   "urlPrefix": "https://public.org/book/"}}]}
        courses, report = collect({"sources": [source]}, fetch)
        self.assertEqual(calls, ["https://example.org/version", "https://example.org/shard"])
        self.assertEqual(courses, [])
        self.assertIn("https://public.org/book/book%2Fone", report["sources"][0]["discovered"])
        self.assertFalse(any("private" in s for s in report["sources"][0]["discovered"]))

    def test_dynamic_catalog_protected_sibling_does_not_hide_public_record(self):
        from discovery import collect
        source = {"id": "mixed", "allowedHosts": ["example.org"],
                  "jsonCatalogs": [{"url": "https://example.org/api", "itemsPath": "items", "urlPath": "url"}]}
        _, report = collect({"sources": [source]}, lambda url: (
            b'{"items":[{"url":"/good"},{"url":"/protected","custom_properties":{"encryption":"drm"}}]}',
            url, 1))
        self.assertEqual(report["sources"][0]["discovered"], ["https://example.org/good"])

    def test_dynamic_catalog_rejects_foreign_next_page_and_truncates_explicit_limit(self):
        from discovery import collect
        source = {"id": "limit", "allowedHosts": ["example.org"],
                  "jsonCatalogs": [{"url": "https://example.org/api", "itemsPath": "items",
                                   "pagination": {"nextPath": "next", "maxPages": 1}}]}
        _, report = collect({"sources": [source]}, lambda url: (
            b'{"items":["/lesson"],"next":"/api?page=2"}', url, 1))
        self.assertTrue(report["sources"][0]["paginationTruncated"])
        _, report = collect({"sources": [source]}, lambda url: (
            b'{"items":["/lesson"],"next":"https://other.org/api"}', url, 1))
        self.assertEqual(report["sources"][0]["attempted"], 1)
        self.assertFalse(report["sources"][0]["budgetExhausted"])

    def test_dynamic_catalog_search_pagination_and_shared_budget(self):
        from discovery import collect
        requested = []
        def fetch(url):
            requested.append(url)
            page = int(urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["page"][0])
            return json.dumps({"data": {"list": [{"href": f"/lesson/{page}"}]}}).encode(), url, 1
        source = {"id": "dynamic", "allowedHosts": ["example.org"], "maxPages": 2,
                  "jsonCatalogs": [{"url": "https://example.org/search",
                                   "itemsPath": "data.list", "urlPath": "href",
                                   "search": {"parameter": "q", "terms": ["七年级 数学"]},
                                   "pagination": {"parameter": "page", "maxPages": 3}}]}
        courses, report = collect({"sources": [source]}, fetch)
        self.assertEqual(courses, [])
        row = report["sources"][0]
        self.assertEqual(row["searchPages"], 2)
        self.assertEqual(row["attempted"], 2)
        self.assertTrue(row["budgetExhausted"])
        self.assertEqual(row["discovered"], ["https://example.org/lesson/1",
                                            "https://example.org/lesson/2"])
        self.assertEqual(urllib.parse.parse_qs(urllib.parse.urlsplit(requested[0]).query)["q"],
                         ["七年级 数学"])

    def test_dynamic_catalog_next_links_stop_on_cycles_and_foreign_hosts(self):
        from discovery import collect
        calls = []
        def fetch(url):
            calls.append(url)
            return b'{"rooms":[{"url":"/lesson"}],"next":"/api"}', url, 1
        source = {"id": "next", "allowedHosts": ["example.org"], "maxPages": 6,
                  "jsonCatalogs": [{"url": "https://example.org/api", "itemsPath": "rooms",
                                   "urlPath": "url", "pagination": {"nextPath": "next", "maxPages": 5}}]}
        _, report = collect({"sources": [source]}, fetch)
        self.assertEqual(len(calls), 1)
        self.assertEqual(report["sources"][0]["jsonPages"], 1)
        source["jsonCatalogs"][0]["url"] = "https://external.org/api"
        _, report = collect({"sources": [source]}, fetch)
        self.assertEqual(report["sources"][0]["attempted"], 0)
        self.assertEqual(len(calls), 1)

    def test_embedded_json_uses_explicit_paths_without_executing_scripts(self):
        from discovery import collect
        def fetch(url):
            return (b'<script type="application/json">{"props":{"items":[{"url":"/lesson"}]}}</script>'
                    b'<script>throw new Error("never execute");</script>', url, 1)
        source = {"id": "embedded", "seeds": ["https://example.org/"],
                  "embeddedJson": [{"itemsPath": "props.items", "urlPath": "url"}]}
        courses, report = collect({"sources": [source]}, fetch)
        self.assertEqual(courses, [])
        self.assertEqual(report["sources"][0]["embeddedJsonLinks"], 1)
        self.assertEqual(report["sources"][0]["discovered"], ["https://example.org/lesson"])

    def test_dynamic_catalog_restricted_rows_and_signed_links_are_not_discovered(self):
        from discovery import collect
        def fetch(url):
            return (b'{"items":[{"url":"/good"},{"url":"/private","requiresLogin":true},'
                    b'{"url":"/signed?token=secret"},{"url":"https://user:pass@example.org/a"}]}', url, 1)
        source = {"id": "filtered", "allowedHosts": ["example.org"],
                  "jsonCatalogs": [{"url": "https://example.org/api", "itemsPath": "items", "urlPath": "url"}]}
        _, report = collect({"sources": [source]}, fetch)
        self.assertEqual(report["sources"][0]["discovered"], ["https://example.org/good"])
        self.assertNotIn("secret", json.dumps(report))

    def test_dynamic_catalog_errors_consume_budget_and_do_not_expose_queries(self):
        from discovery import collect
        calls = []
        def fetch(url):
            calls.append(url)
            raise ValueError("secret")
        source = {"id": "failed", "allowedHosts": ["example.org"], "maxPages": 1,
                  "jsonCatalogs": [{"url": "https://example.org/search",
                                   "search": {"parameter": "q", "terms": ["one", "two"]}}]}
        _, report = collect({"sources": [source]}, fetch)
        self.assertEqual(len(calls), 1)
        self.assertTrue(report["sources"][0]["budgetExhausted"])
        self.assertNotIn("secret", json.dumps(report))

    def test_dynamic_official_index_supports_comma_separated_shards(self):
        from discovery import collect
        source = {"id": "shards", "allowedHosts": ["example.org"],
                  "jsonCatalogs": [{"url": "https://example.org/version",
                                   "itemsPath": "urls", "split": ","}]}
        _, report = collect({"sources": [source]},
                            lambda url: (b'{"urls":"https://example.org/one,https://example.org/two"}', url, 1))
        self.assertEqual(report["sources"][0]["discovered"],
                         ["https://example.org/one", "https://example.org/two"])

    def test_source_inventory_accounts_for_framework_without_claiming_playback(self):
        from source_registry import load, report
        registry = load()
        inventory = report(registry)
        self.assertEqual(inventory["regionCount"], 34)
        self.assertEqual(inventory["sourceCount"], 38)
        self.assertEqual(len({s["id"] for s in inventory["sources"]}), 38)
        self.assertEqual(sum(bool(r.get("portalName")) for r in registry["regions"]), 31)
        self.assertEqual(sum(not r["sourceIds"] for r in inventory["regions"]), 3)
        self.assertFalse(any("playable" in s for s in inventory["sources"]))

    def test_source_inventory_rejects_missing_region_duplicate_and_unknown_adapter(self):
        from source_registry import load
        original = json.loads(Path(__file__).with_name("source-registry.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "registry.json"
            for mutation in ("region", "duplicate", "adapter"):
                data = json.loads(json.dumps(original))
                if mutation == "region":
                    data["regions"].pop()
                elif mutation == "duplicate":
                    data["sources"].append(data["sources"][0])
                else:
                    data["sources"][0]["adapter"] = "unknown"
                path.write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaises(ValueError):
                    load(path)

    def test_source_inventory_rejects_credentials_and_signed_urls(self):
        from source_registry import public_url
        for value in ("http://example.org/", "https://user:secret@example.org/",
                      "https://example.org/?token=secret",
                      "https://example.org/#secret"):
            with self.assertRaises(ValueError):
                public_url(value)
        self.assertEqual(public_url("https://example.org/?name=test"),
                         "https://example.org/?name=test")

    def test_source_inventory_rotates_bounded_discovery_and_keeps_metadata_separate(self):
        from source_registry import load, prepare
        registry = load()
        options = {"maxSourcesPerRun": 2}
        first, state = prepare(options, registry=registry)
        second, next_state = prepare(options, state, registry)
        self.assertEqual(len(first), 2)
        self.assertEqual(len(second), 2)
        self.assertFalse({s["id"] for s in first} & {s["id"] for s in second})
        all_ids = set()
        state = {}
        for _ in range(18):
            rows, state = prepare(options, state, registry)
            all_ids.update(s["id"].removeprefix("registry-") for s in rows)
            self.assertTrue(all(s["mode"] == "discover" and s["maxPages"] == 1
                                and s["maxDepth"] == 0 for s in rows))
        self.assertEqual(all_ids, {s["id"] for s in registry["sources"] if s["discovery"]})
        self.assertEqual(next_state["nextOffset"], 4)
        self.assertEqual(prepare({"maxSourcesPerRun": 0}, registry=registry)[0], [])
        self.assertLessEqual(len(prepare({"maxSourcesPerRun": 999}, registry=registry)[0]), 8)

    def test_source_inventory_audit_does_not_leak_errors_or_claim_media(self):
        from source_registry import audit
        def fetch(url):
            if "fail" in url:
                raise ValueError("private token=secret")
            return b"<html>login shell</html>", "https://external.org/?token=secret", 3
        registry = {"regions": [], "evidence": {}, "sources": [
            {"id": "redirect", "url": "https://example.org/", "access": "public", "status": "discovery-only"},
            {"id": "failed", "url": "https://example.org/fail", "access": "unknown", "status": "discovery-only"},
            {"id": "disabled", "url": "https://example.org/", "access": "mixed", "status": "disabled"}]}
        result = audit(registry, fetch)
        self.assertEqual([r["state"] for r in result["checks"]],
                         ["redirect-review", "failed", "skipped-by-policy"])
        self.assertNotIn("secret", json.dumps(result))

    def test_source_inventory_integration_preserves_discovery_and_courses(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder)
            config = {"sourceInventory": {"enabled": True, "maxSourcesPerRun": 1},
                      "publicDiscovery": {"sources": [
                          {"id": "existing", "seeds": ["https://example.org/"]}]}}
            with patch.object(module, "fetch", return_value=(b"<html></html>", "https://example.org/", 1)):
                with self.assertRaisesRegex(ValueError, "No valid courses"):
                    module.publish(config, output)
            inventory = json.loads((output / "source-inventory.json").read_text(encoding="utf-8"))
            discovery = json.loads((output / "source-discovery.json").read_text(encoding="utf-8"))
            self.assertEqual(inventory["nextOffset"], 1)
            self.assertEqual(discovery["sources"][0]["id"], "existing")
            self.assertEqual(len(discovery["sources"]), 2)
            self.assertFalse((output / "education.json").exists())

    def test_seekable_probe_removes_temporary_file_on_decode_failure(self):
        paths = []
        def fail(body, filename):
            paths.append(Path(filename))
            self.assertIsNone(body)
            self.assertEqual(Path(filename).read_bytes(), b"mp4 data")
            raise ValueError("test failure")
        with patch.object(module, "_decode_sample", side_effect=fail):
            with self.assertRaisesRegex(ValueError, "test failure"):
                module.decode_sample(b"mp4 data", seekable=True)
        self.assertFalse(paths[0].exists())
        self.assertFalse(paths[0].parent.exists())

    def test_full_file_fetch_stops_at_total_deadline(self):
        from unittest.mock import MagicMock
        response = MagicMock()
        response.__enter__.return_value = response
        response.read1.return_value = b"data"
        opener = MagicMock()
        opener.open.return_value = response
        with patch.object(module, "validate_url"), \
                patch.object(module.urllib.request, "build_opener", return_value=opener), \
                patch.object(module.time, "monotonic", side_effect=[0, 0, 21]):
            with self.assertRaisesRegex(TimeoutError, "total download deadline"):
                module.fetch("https://example.org/a.mp4", total_seconds=20)
        response.__exit__.assert_called_once()

    def test_tail_index_mp4_is_inconclusive_not_proven_broken(self):
        failure = subprocess.CalledProcessError(
            1, ["ffprobe"], stderr=b"moov atom not found")
        with patch.object(module.shutil, "which", return_value="media-tool"), \
                patch.object(module.subprocess, "run", side_effect=failure):
            with self.assertRaisesRegex(ValueError, "MP4 index absent") as raised:
                module.decode_sample(b"\x00\x00\x00\x18ftypisom")
        self.assertEqual(module.failure_code([str(raised.exception)], 1),
                         "sample-index-missing")

    def test_opted_in_mp4_falls_back_to_bounded_full_file(self):
        with patch.object(module, "video_sample", return_value=(b"\x00\x00\x00\x18ftypisom", 4)), \
                patch.object(module, "decode_sample",
                             side_effect=[ValueError("MP4 index absent from bounded sample"),
                                          {"width": 640, "height": 360,
                                           "codec_name": "h264"}]), \
                patch.object(module, "probe_tail_index", side_effect=ValueError("range unsupported")), \
                patch.object(module, "fetch", return_value=(b"complete mp4", "https://example.org/a.mp4", 8)):
            candidate = {"url": "https://example.org/a.mp4",
                         "allowFullFileProbe": True}
            with patch.object(module, "now", return_value=dt.datetime.now(dt.timezone.utc)):
                result = module.probe(candidate)
        self.assertEqual(result["verification"], "bounded-video-frame")
        self.assertEqual(result["latencyMs"], 12)

    def test_tail_index_probe_decodes_locally_and_removes_sample(self):
        from unittest.mock import MagicMock
        response, opener, paths = MagicMock(), MagicMock(), []
        response.__enter__.return_value = response
        response.status = 206
        response.headers = {"Content-Range": "bytes 0-7/8"}
        response.read1.side_effect = [b"ftypmoov", b""]
        opener.open.return_value = response

        def decode(body, filename):
            self.assertIsNone(body)
            paths.append(Path(filename))
            self.assertEqual(Path(filename).read_bytes(), b"ftypmoov")
            return {"width": 640, "height": 360}

        with patch.object(module, "validate_url"), \
                patch.object(module.urllib.request, "build_opener", return_value=opener), \
                patch.object(module, "_decode_sample", side_effect=decode):
            properties, _ = module.probe_tail_index("https://example.org/a.mp4", {}, b"ftyp")
        self.assertEqual(properties["width"], 640)
        self.assertFalse(paths[0].exists())
        request = opener.open.call_args.args[0]
        self.assertEqual(request.get_header("Range"), "bytes=-2097152")

    def test_partial_fetch_does_not_wait_for_entire_range(self):
        from unittest.mock import MagicMock
        response, opener = MagicMock(), MagicMock()
        response.__enter__.return_value = response
        response.status = 206
        response.headers = {}
        response.read1.side_effect = [b"1234567890", b"second"]
        opener.open.return_value = response
        with patch.object(module, "validate_url"), \
                patch.object(module.urllib.request, "build_opener", return_value=opener):
            body, _, _ = module.fetch("https://example.org/video", limit=10,
                                      partial=True, total_seconds=12)
        self.assertEqual(body, b"1234567890")
        self.assertEqual(response.read1.call_count, 1)

    def test_tail_index_rejects_unbounded_or_invalid_range_before_read(self):
        from unittest.mock import MagicMock
        for status, value in ((200, ""), (206, "bytes 0-7/999999999"),
                              (206, "bytes 1-7/8"), (206, "bytes 0-6/8")):
            with self.subTest(status=status, value=value):
                response, opener = MagicMock(), MagicMock()
                response.__enter__.return_value = response
                response.status = status
                response.headers = {"Content-Range": value}
                opener.open.return_value = response
                with patch.object(module, "validate_url"), \
                        patch.object(module.urllib.request, "build_opener", return_value=opener), \
                        patch.object(module, "_decode_sample") as decode:
                    with self.assertRaises(ValueError):
                        module.probe_tail_index("https://example.org/a.mp4", {}, b"ftyp")
                response.read1.assert_not_called()
                decode.assert_not_called()

    def test_tail_index_success_skips_full_file_download(self):
        properties = {"width": 640, "height": 360, "codec_name": "h264"}
        with patch.object(module, "video_sample", return_value=(b"\x00\x00\x00\x18ftypisom", 4)), \
                patch.object(module, "decode_sample",
                             side_effect=ValueError("MP4 index absent from bounded sample")), \
                patch.object(module, "probe_tail_index", return_value=(properties, 8)), \
                patch.object(module, "fetch") as fetch:
            result = module.probe({"url": "https://example.org/a.mp4", "allowFullFileProbe": True})
        fetch.assert_not_called()
        self.assertEqual(result["verification"], "bounded-video-frame")
        self.assertEqual(result["latencyMs"], 12)

    def test_wuhan_only_accepts_explicit_public_media_and_keeps_archive_year(self):
        from wuhan import collect, PAGE
        page = b'<a index="1" ym="202002">Week</a>'
        rows = [
            {"id": "a", "name": "Lesson", "grade": "1", "subject": "数学",
             "startTime": "1581292800", "speUrl":
             PAGE + "mp4.html?video=https%3A%2F%2Fexample.org%2F%E8%AF%BE.mp4"},
            {"id": "b", "name": "Web only", "grade": "1", "subject": "数学",
             "startTime": "1581292800", "speUrl": "https://other.org/watch?v=1"},
            {"id": "c", "name": "Excluded exercise", "grade": "1", "subject": "眼保健操",
             "startTime": "1581292800"},
        ]
        def fetch(url):
            return (page if url == PAGE else json.dumps(
                {"code": "000000", "list": rows}).encode(), url, 1)
        courses, report = collect({"maxRequests": 1}, fetch)
        self.assertEqual(report["archiveYears"], [2020])
        self.assertEqual(report["explicitMedia"], 1)
        self.assertEqual(report["webOnlyRows"], 1)
        self.assertTrue(report["truncated"])
        self.assertEqual(courses[0]["schoolYear"], "未标注学年")
        self.assertEqual(courses[0]["lessons"][0]["candidates"][0]["url"],
                         "https://example.org/%E8%AF%BE.mp4")
        self.assertEqual(courses[0]["lessons"][1]["candidates"], [])
        self.assertTrue(courses[0]["collectionIncomplete"])

    def test_wuhan_bad_row_does_not_discard_following_public_lessons(self):
        from wuhan import collect, PAGE
        valid = {"id": "valid", "name": "Lesson", "grade": "1", "subject": "数学",
                 "startTime": "1581292800", "speUrl":
                 PAGE + "mp4.html?video=https%3A%2F%2Fexample.org%2Flesson.mp4"}
        rows = [None, {**valid, "id": "bad-time", "startTime": "unknown"},
                {**valid, "id": "bad-player", "speUrl": 42}, valid]
        def fetch(url):
            return (b'<a index="1" ym="202002">Week</a>' if url == PAGE else
                    json.dumps({"code": "000000", "list": rows}).encode(), url, 1)
        courses, report = collect({"maxRequests": 12}, fetch)
        self.assertEqual(len(courses), 1)
        self.assertEqual([lesson["id"] for lesson in courses[0]["lessons"]],
                         ["wuhan-valid"])
        self.assertEqual(report["invalidRows"], 14)
        self.assertEqual(report["errors"], [])
        self.assertTrue(courses[0]["collectionIncomplete"])

    def test_wuhan_explicit_week_selection_remains_partial(self):
        from wuhan import collect, PAGE
        row = {"id": "a", "name": "Lesson", "grade": "1", "subject": "数学",
               "startTime": "1581292800"}
        def fetch(url):
            return (b'<a index="1" ym="202002">Week</a>' if url == PAGE else
                    json.dumps({"code": "000000", "list": [row]}).encode(), url, 1)
        courses, report = collect({"weeks": [1], "maxRequests": 12}, fetch)
        self.assertFalse(report["truncated"])
        self.assertTrue(courses[0]["collectionIncomplete"])

    def test_wuhan_failure_is_reported_and_request_budget_is_bounded(self):
        from wuhan import collect, PAGE
        def fetch(url):
            if url == PAGE:
                return b'<a index="1" ym="202002">Week</a>', url, 1
            raise TimeoutError("timeout?secret=not-for-report")
        courses, report = collect({"maxRequests": 2}, fetch)
        self.assertEqual(courses, [])
        self.assertEqual(report["attempted"], 2)
        self.assertEqual(len(report["errors"]), 2)
        self.assertNotIn("secret", json.dumps(report))

    def test_wuhan_checkpoint_reaches_all_grades_and_wraps_after_failures(self):
        from wuhan import collect, PAGE
        state = {}
        def fetch(url):
            if url == PAGE:
                return b'<a index="1" ym="202002">Week</a>', url, 1
            raise TimeoutError("unavailable")
        observed = []
        for _ in range(6):
            _, report = collect({"maxRequests": 2}, fetch, state)
            observed.extend(report["catalogs"])
            self.assertEqual(report["remainingCatalogs"], 10)
        self.assertEqual(observed, [f"wuhan-{grade}-1" for grade in range(1, 13)])
        self.assertEqual(state["nextCatalog"], "1:1")

    def test_wuhan_checkpoint_recovers_when_advertised_weeks_change(self):
        from wuhan import collect, PAGE
        state = {"nextCatalog": "99:7"}
        def fetch(url):
            if url == PAGE:
                return b'<a index="2" ym="202002">Week</a>', url, 1
            return b'{"code":"000000","list":[]}', url, 1
        _, report = collect({"maxRequests": 1}, fetch, state)
        self.assertEqual(report["catalogs"], ["wuhan-1-2"])
        self.assertEqual(state["nextCatalog"], "2:2")
        _, report = collect({"weeks": [99]}, fetch, state)
        self.assertEqual(report["attempted"], 0)
        self.assertNotIn("nextCatalog", state)

    def test_baseline_rejects_unscoped_and_duplicate_book_claims(self):
        from coverage_audit import summarize
        courses = [{"id": "a", "grade": "一年级"}]
        book = {"id": "book", "evidenceUrl": "https://example.org/book",
                "courseIds": ["a"], "lessons": [{"id": "one", "title": "One"}]}
        self.assertEqual(summarize(courses, {}, {"textbooks": [book]})["expectedLessons"], 1)
        for books in ([book, book],
                      [{**book, "courseIds": ["missing"]}],
                      [{**book, "lessons": book["lessons"] * 2}],
                      [{**book, "evidenceUrl": "https://user:secret@example.org/book"}]):
            with self.assertRaises(ValueError):
                summarize(courses, {}, {"textbooks": books})

    def test_baseline_matching_keeps_course_namespace_and_volume_cells(self):
        from coverage_audit import summarize
        courses = [{"id": ident, "grade": "一年级", "subject": "数学",
                    "edition": "人教版", "term": term}
                   for ident, term in (("a", "上册"), ("b", "下册"))]
        documents = {"a": [{"id": "one", "media": []}],
                     "b": [{"id": "one", "media": [{"url": "https://example.org/video.mp4"}]}]}
        lesson = {"id": "chapter", "title": "Chapter", "resourceIds": ["one"]}
        book = {"id": "book", "evidenceUrl": "https://example.org/catalog",
                "courseIds": ["a", "b"], "lessons": [lesson]}
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            summarize(courses, documents, {"textbooks": [book]})
        lesson.pop("resourceIds")
        lesson["resourceRefs"] = [{"course": "a", "lesson": "one"}]
        result = summarize(courses, documents, {"textbooks": [book]})
        self.assertEqual(result["matchedLessons"], 0)
        self.assertEqual({c["term"]: c["uniquePlayableVideos"]
                          for c in result["classificationCells"]}, {"上册": 0, "下册": 1})
        lesson["resourceRefs"] = [{"course": "b", "lesson": "one"}]
        self.assertEqual(summarize(courses, documents, {"textbooks": [book]})["matchedLessons"], 1)

    def test_media_matching_uses_namespaced_identity_not_title(self):
        from matching import associate
        courses = [{"id": ident} for ident in ("a", "b", "c")]
        docs = {
            "a": [{"id": "one", "title": "same", "media": [
                {"url": "https://example.org/old", "resolver": "official", "resourceId": "1"}]}],
            "b": [{"id": "two", "title": "different", "media": [
                {"url": "https://example.org/new", "resolver": "official", "resourceId": "1"}]}],
            "c": [{"id": "three", "title": "same", "media": [
                {"url": "https://example.org/third", "resolver": "other", "resourceId": "1"}]}]}
        result = associate(courses, docs)
        self.assertEqual(len(result["mediaAssociations"]), 1)
        self.assertEqual(result["mediaAssociations"][0]["members"],
                         [{"course": "a", "lesson": "one"}, {"course": "b", "lesson": "two"}])

    def test_reviewed_matches_require_evidence_and_explicit_same_book(self):
        from matching import associate
        courses = [{"id": ident, "grade": "一年级", "subject": "数学",
                    "edition": "人教版", "term": "上册"} for ident in ("a", "b")]
        docs = {ident: [{"id": "one", "media": []}] for ident in ("a", "b")}
        mapping = {"members": [{"course": ident, "lesson": "one"} for ident in ("a", "b")],
                   "evidenceUrl": "https://example.org/catalog", "evidenceNote": "Explicit mapping"}
        self.assertEqual(len(associate(courses, docs, [mapping])["reviewedAssociations"]), 1)
        for query in ("token=secret", "Authorization=secret", "signature=secret",
                      "cookie=secret", "%74oken=secret"):
            mapping["evidenceUrl"] = "https://example.org/catalog?" + query
            self.assertEqual(len(associate(courses, docs, [mapping])["rejectedMappings"]), 1)
        mapping["evidenceUrl"] = "https://example.org/catalog?year=2026"
        self.assertEqual(len(associate(courses, docs, [mapping])["reviewedAssociations"]), 1)
        courses[1]["term"] = "下册"
        self.assertEqual(len(associate(courses, docs, [mapping])["rejectedMappings"]), 1)
        courses[1]["term"] = "未标注册次"
        self.assertEqual(len(associate(courses, docs, [mapping])["rejectedMappings"]), 1)
        mapping["evidenceUrl"] = "https://user:password@example.org/catalog"
        self.assertEqual(len(associate(courses, docs, [mapping])["rejectedMappings"]), 1)

    def test_reviewed_media_merge_shares_only_fresh_verified_routes(self):
        from matching import merge_reviewed_media
        now = dt.datetime(2026, 12, 17, tzinfo=dt.timezone.utc)
        courses = [{"id": ident, "grade": "一年级", "subject": "数学",
                    "edition": "人教版", "term": "上册"} for ident in ("a", "b")]
        media = {"url": "https://example.org/lesson.m3u8", "latencyMs": 10,
                 "width": 640, "height": 360, "verification": "bounded-video-frame",
                 "checkedAt": "2026-12-16T00:00:00Z", "validUntil": "2026-12-18T00:00:00Z"}
        docs = {"a": [{"id": "one", "media": [media]}],
                "b": [{"id": "two", "media": []}]}
        mapping = {"members": [{"course": "a", "lesson": "one"},
                               {"course": "b", "lesson": "two"}],
                   "evidenceUrl": "https://example.org/textbook",
                   "evidenceNote": "Reviewed official matching table"}
        self.assertEqual(merge_reviewed_media(courses, docs, [], now)["changedCourses"], [])
        self.assertEqual(docs["b"][0]["media"], [])
        courses[1]["term"] = "下册"
        rejected = merge_reviewed_media(courses, docs, [mapping], now)
        self.assertEqual(len(rejected["rejectedMappings"]), 1)
        self.assertEqual(docs["b"][0]["media"], [])
        courses[1]["term"] = "上册"
        result = merge_reviewed_media(courses, docs, [mapping], now)
        self.assertEqual(result["mergedMediaReferences"], 1)
        self.assertEqual(docs["b"][0]["media"][0]["url"], media["url"])
        self.assertEqual(docs["b"][0]["media"][0]["reviewedAlternative"],
                         {"course": "a", "lesson": "one",
                          "evidenceUrl": mapping["evidenceUrl"]})
        merge_reviewed_media(courses, docs, [], now)
        self.assertEqual(docs["b"][0]["media"], [])
        stale = {**media, "validUntil": "2026-12-16T00:00:00Z"}
        docs["a"][0]["media"] = [stale]
        docs["b"][0]["media"] = []
        result = merge_reviewed_media(courses, docs, [mapping], now)
        self.assertEqual(result["mergedMediaReferences"], 0)
        self.assertEqual(docs["b"][0]["media"], [])
        for invalid in (
                {**media, "checkedAt": "2026-12-18T00:00:00Z"},
                {**media, "checkedAt": "invalid"},
                {**media, "verification": "metadata-only"}):
            docs["a"][0]["media"] = [invalid]
            docs["b"][0]["media"] = []
            result = merge_reviewed_media(courses, docs, [mapping], now)
            self.assertEqual(result["mergedMediaReferences"], 0)
            self.assertEqual(docs["b"][0]["media"], [])

    def test_publisher_persists_reviewed_alternatives_and_availability(self):
        first = self.course()
        second = {**self.course(), "id": "alternative",
                  "lessons": [{"id": "two", "title": "Lesson 1", "candidates": []}]}
        mapping = {"members": [{"course": first["id"], "lesson": "one"},
                               {"course": second["id"], "lesson": "two"}],
                   "evidenceUrl": "https://example.org/mapping",
                   "evidenceNote": "Reviewed same textbook lesson"}
        checked = module.now()
        media = {"url": "https://example.org/a.mp4", "latencyMs": 5,
                 "verification": "bounded-video-frame", "checkedAt": checked.isoformat(),
                 "validUntil": (checked + dt.timedelta(hours=1)).isoformat()}
        with tempfile.TemporaryDirectory() as temporary, \
                patch.object(module, "probe", return_value=media) as probe:
            output = Path(temporary)
            module.publish({"courses": [first, second], "lessonMappings": [mapping]}, output)
            index = json.loads((output / "education.json").read_text(encoding="utf-8"))
            row = next(course for course in index["courses"] if course["id"] == "alternative")
            document = json.loads((output / row["lessonsUrl"]).read_text(encoding="utf-8"))
            self.assertEqual(row["playableCount"], 1)
            self.assertEqual(row["playableUntil"], media["validUntil"])
            self.assertEqual(document["lessons"][0]["status"], "available")
            self.assertNotIn("reason", document["lessons"][0])
            self.assertEqual(document["lessons"][0]["media"][0]["url"], media["url"])
            self.assertEqual(document["lessons"][0]["media"][0]["reviewedAlternative"]["course"],
                             first["id"])
            probe.assert_called_once()
            retained = [{**first, "discoveryOnly": True},
                        {**second, "discoveryOnly": True}]
            module.publish({"courses": retained}, output)
            updated = json.loads((output / "education.json").read_text(encoding="utf-8"))
            self.assertFalse(any(course["id"] == "alternative" for course in updated["courses"]))
            probe.assert_called_once()

    def test_reviewed_alternatives_do_not_propagate_through_other_mappings(self):
        from matching import merge_reviewed_media
        reference = dt.datetime(2026, 12, 17, tzinfo=dt.timezone.utc)
        courses = [{"id": ident, "grade": "一年级", "subject": "数学",
                    "edition": "人教版", "term": "上册"} for ident in ("a", "b", "c")]
        media = {"url": "https://example.org/video.mp4", "verification": "bounded-video-frame",
                 "checkedAt": "2026-12-16T00:00:00Z", "validUntil": "2026-12-18T00:00:00Z"}
        docs = {ident: [{"id": "one", "media": [media] if ident == "a" else []}]
                for ident in ("a", "b", "c")}
        mappings = [{"members": [{"course": ident, "lesson": "one"} for ident in pair],
                     "evidenceUrl": "https://example.org/review", "evidenceNote": "Reviewed pair"}
                    for pair in (("a", "b"), ("b", "c"))]
        merge_reviewed_media(courses, docs, mappings, reference)
        self.assertTrue(docs["b"][0]["media"])
        self.assertEqual(docs["c"][0]["media"], [])
        merge_reviewed_media(courses, docs, mappings, reference)
        self.assertEqual(docs["c"][0]["media"], [])

    def test_explicit_grade_aliases_do_not_infer_topics_or_conflicts(self):
        from classification import grade, title_grade
        for label, expected in (("初一", "七年级"), ("8年级", "八年级"),
                                ("高2", "高二"), ("高一年级", "高一")):
            self.assertEqual(grade(label), expected)
            self.assertEqual(title_grade("数学 " + label + " 下册"), expected)
        for title in ("初中数学 有理数", "高中数学", "一年级 二年级联合课堂",
                      "十一年级", "10年级", "高一 高二", "一至二年级", "3-4年级"):
            self.assertEqual(title_grade(title), "")

    def test_acceptance_command_reports_missing_coverage_as_failure(self):
        import acceptance
        from unittest.mock import patch
        for state, expected in (("passed", 0), ("missing", 1), ("failed", 1)):
            with patch("sys.argv", ["acceptance", "--index", "index.json",
                                    "--report", "report.json"]), \
                    patch.object(acceptance, "run", return_value={
                        "grades": {"test-grade": {"status": state}}}), \
                    patch("builtins.print"):
                self.assertEqual(acceptance.main(), expected)

    def test_acceptance_uses_same_public_resolver_as_android(self):
        from acceptance import resolve
        ident = "a" * 32
        old = {"url": "https://old.example.org/video.m3u8",
               "resolver": "cctv-public", "resourceId": ident}
        calls = []
        def download(url, limit, headers):
            calls.append(url)
            address = "https://media.example.org/" + ident + "/main.m3u8"
            return json.dumps({"hls_url": address}).encode(), url, 1
        result = resolve(old, download)
        self.assertEqual(result["url"], "https://media.example.org/" + ident + "/main.m3u8")
        self.assertEqual(len(calls), 1)
        self.assertEqual(old["url"], "https://old.example.org/video.m3u8")

    def test_acceptance_rejects_unknown_and_invalid_public_resolution(self):
        from acceptance import resolve
        for resolver, ident in (("unknown", "a" * 32), ("cctv-public", "invalid")):
            with self.assertRaises(ValueError):
                resolve({"resolver": resolver, "resourceId": ident},
                        lambda *args: self.fail("Invalid IDs must not be fetched"))
        for address in ("http://media.example.org/" + "a" * 32 + "/main.m3u8",
                        "https://user:secret@media.example.org/" + "a" * 32 + "/main.m3u8",
                        "https://media.example.org/wrong/main.m3u8"):
            with self.assertRaises(ValueError):
                resolve({"resolver": "cctv-public", "resourceId": "a" * 32},
                        lambda url, limit, headers: (
                            json.dumps({"hls_url": address}).encode(), url, 1))

    def test_acceptance_decodes_opening_middle_and_tail(self):
        from acceptance import inspect
        playlist = "#EXTM3U\n" + "".join(
            f"#EXTINF:10,\n{i}.ts\n" for i in range(8)) + "#EXT-X-ENDLIST\n"
        requested = []
        def download(url, limit, headers):
            requested.append(url)
            return (playlist.encode() if url.endswith(".m3u8") else b"video"), url, 1
        report = inspect({"url": "https://example.org/a.m3u8"}, download, lambda body: {})
        self.assertEqual(report["samples"]["opening"]["durationSeconds"], 20)
        self.assertEqual(requested[1:], [
            f"https://example.org/{i}.ts" for i in (0, 1, 4, 7)])

    def test_acceptance_rejects_encrypted_live_and_byte_range(self):
        from acceptance import segments
        for playlist in ("#EXTM3U\n#EXTINF:10,\na.ts",
                         "#EXT-X-KEY:METHOD=AES-128\n#EXT-X-ENDLIST",
                         "#EXT-X-BYTERANGE:100\n#EXT-X-ENDLIST"):
            with self.assertRaises(ValueError):
                segments(playlist, "https://example.org/a.m3u8")

    def test_acceptance_does_not_pass_on_short_opening_budget(self):
        from acceptance import inspect
        playlist = "#EXTM3U\n" + "#EXTINF:1,\na.ts\n" * 25 + "#EXT-X-ENDLIST"
        with self.assertRaisesRegex(ValueError, "budget insufficient"):
            inspect({"url": "https://example.org/a.m3u8"},
                    lambda url, limit, headers: (playlist.encode(), url, 1),
                    lambda body: {})

    def test_acceptance_decode_failure_is_not_ignored(self):
        from acceptance import inspect
        def decode(body):
            raise ValueError("Video frame decode failed")
        with self.assertRaisesRegex(ValueError, "decode failed"):
            inspect({"url": "https://example.org/a.m3u8"},
                    lambda url, limit, headers: (
                        b"#EXTM3U\n#EXTINF:10,\na.ts\n#EXT-X-ENDLIST", url, 1), decode)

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

    def test_gap_scheduler_prioritizes_uncovered_subject_and_volume_without_starvation(self):
        from scheduling import select_batch
        pairs = [({"id": ident}, {"zxxnj": "七年级", "zxxxk": subject,
                                  "zxxbb": "人教版", "zxxcc": term})
                 for ident, subject, term in [
                     ("covered", "数学", "上册"), ("gap", "数学", "下册"),
                     ("other", "语文", "上册")]]
        coverage = {"classificationCells": [
            {"grade": "七年级", "subject": "数学", "edition": "人教版",
             "term": "上册", "uniquePlayableVideos": 20}]}
        self.assertEqual(select_batch(pairs, {}, 1, coverage)[0][0]["id"], "gap")
        self.assertEqual(select_batch(pairs, {"gap": 12}, 1, coverage)[0][0]["id"],
                         "other")
        self.assertEqual({p[0]["id"] for p in select_batch(pairs, {}, 3, coverage)},
                         {"covered", "gap", "other"})

    def test_reviewed_matches_reject_conflicting_optional_classification(self):
        from matching import associate
        courses = [{"id": ident, "grade": "高一", "subject": "数学",
                    "edition": "人教版", "term": "上册"} for ident in ("a", "b")]
        docs = {ident: [{"id": "one", "media": []}] for ident in ("a", "b")}
        mapping = {"members": [{"course": ident, "lesson": "one"} for ident in ("a", "b")],
                   "evidenceUrl": "https://example.org/catalog", "evidenceNote": "Reviewed"}
        for field in ("volume", "module", "schoolYear"):
            courses[0][field] = "explicit"
            self.assertEqual(len(associate(courses, docs, [mapping])["rejectedMappings"]), 1)
            courses[1][field] = "different"
            self.assertEqual(len(associate(courses, docs, [mapping])["rejectedMappings"]), 1)
            courses[1][field] = "explicit"
            self.assertEqual(len(associate(courses, docs, [mapping])["reviewedAssociations"]), 1)
            del courses[0][field]
            del courses[1][field]

    def test_textbook_gaps_generate_scoped_backfill_and_scheduling_priority(self):
        from coverage_audit import backfill_jobs, summarize
        from scheduling import select_batch
        courses = [{"id": ident, "grade": "七年级", "subject": "数学"}
                   for ident in ("smartedu:a", "smartedu:b")]
        baseline = {"textbooks": [{"id": "book", "evidenceUrl": "https://example.org/book",
                    "courseIds": ["smartedu:b"],
                    "lessons": [{"id": "one", "title": "First lesson"}]}]}
        audit = summarize(courses, {}, baseline)
        jobs = backfill_jobs(courses, audit)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["course"], "smartedu:b")
        self.assertEqual(jobs[0]["baselineLesson"], "one")
        self.assertEqual(jobs[0]["evidenceUrl"], "https://example.org/book")
        pairs = [({"id": ident}, {"zxxnj": "七年级"}) for ident in ("a", "b")]
        self.assertEqual(select_batch(pairs, {}, 1, audit)[0][0]["id"], "b")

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
        self.assertEqual(len(seen), 1)
        self.assertFalse(any("token=" in url for url in seen))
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
        self.assertEqual(next(c for c in courses if c["subject"] == "美术")["edition"], "人美版")

    def test_cctv_explicit_editions_do_not_mix_or_infer_local_adoption(self):
        import cctv_education

        def fetch(url):
            if url.startswith(cctv_education.ALBUMS + "?"):
                result = {"data": {"list": [
                    {"id": "VIDAversions", "title": "同上一堂课二年级数学"}]}}
            elif url.startswith(cctv_education.LESSONS + "?"):
                result = {"data": {"list": [
                    {"guid": "a" * 32, "title": "人教版二年级数学 上册 第一课"},
                    {"guid": "b" * 32, "title": "北师大版二年级数学 上册 第一课"},
                    {"guid": "c" * 32, "title": "二年级数学 上册 第一课"},
                    {"guid": "d" * 32, "title": "人教版与北师大版二年级数学 上册 对比"}]}}
            else:
                result = {"hls_url": "https://example.org/lesson.m3u8"}
            return json.dumps(result).encode(), url, 1

        courses, report = cctv_education.collect({"pages": ["PAGEtest"]}, fetch)
        self.assertEqual(report["lessons"], 4)
        self.assertEqual(len(courses), 3)
        self.assertEqual({c["edition"] for c in courses}, {"人教版", "北师大版", "未标注版本"})
        unknown = next(c for c in courses if c["edition"] == "未标注版本")
        self.assertEqual(len(unknown["lessons"]), 2)
        self.assertEqual(unknown["id"], "cctv-VIDAversions-二年级-上册")
        self.assertTrue(all(c["province"] == "全国通用教材" for c in courses))
        self.assertTrue(all(c["schoolYear"] == "未标注学年" for c in courses))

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
            _, denied_report = cctv_education.collect({"pages": ["PAGEelementary"]}, denied)
        self.assertEqual(denied_calls, 1)
        self.assertEqual(denied_report["errors"][0]["stage"], "album-page")

    def test_cctv_lesson_page_budget_resumes_then_restarts(self):
        import cctv_education as collector
        state, requested = {}, []

        def fetch(url):
            query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
            if url.startswith(collector.ALBUMS + "?"):
                result = {"data": {"list": [{"id": "VIDAlong", "title": "同上一堂课数学"}]}}
            elif url.startswith(collector.LESSONS + "?"):
                page = int(query["p"])
                requested.append(page)
                result = {"data": {"total": 21, "list": [
                    {"guid": f"{number:032x}", "title": "七年级数学 上册"}
                    for number in (range(1, 21) if page == 1 else [21])]}}
            else:
                result = {"hls_url": "https://example.org/lesson.m3u8"}
            return json.dumps(result).encode(), url, 1

        options = {"pages": ["PAGEtest"], "lessonPages": 1}
        first, report = collector.collect(options, fetch, state)
        self.assertEqual(report["lessons"], 20)
        self.assertTrue(first[0]["collectionIncomplete"])
        self.assertEqual(state["lessonNextPages"]["VIDAlong"], 2)
        second, _ = collector.collect(options, fetch, state)
        self.assertEqual(len(second[0]["lessons"]), 1)
        self.assertEqual(second[0]["lessons"][0]["lessonOrder"], 20)
        self.assertTrue(second[0]["collectionIncomplete"])
        self.assertEqual(state["lessonNextPages"]["VIDAlong"], 1)
        collector.collect(options, fetch, state)
        self.assertEqual(requested, [1, 2, 1])

    def test_cctv_temporarily_missing_album_does_not_erase_lesson_cursor(self):
        import cctv_education as collector
        state = {"lessonNextPages": {"VIDAlong": 11, "invalid": 2, "VIDAbool": True}}
        collector.collect({"pages": ["PAGEtest"]},
                          lambda url: (b'{"data":{"list":[]}}', url, 1), state)
        self.assertEqual(state["lessonNextPages"], {"VIDAlong": 11})

    def test_cctv_failed_later_page_keeps_successful_rows_and_retries_page(self):
        import cctv_education as collector
        state = {}

        def fetch(url):
            query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
            if url.startswith(collector.ALBUMS + "?"):
                result = {"data": {"list": [{"id": "VIDAlong", "title": "同上一堂课数学"}]}}
            elif url.startswith(collector.LESSONS + "?"):
                if query["p"] == "2":
                    raise urllib.error.HTTPError(url, 403, "forbidden", {}, None)
                result = {"data": {"total": 21, "list": [
                    {"guid": "a" * 32, "title": "七年级数学 上册"}]}}
            else:
                result = {"hls_url": "https://example.org/lesson.m3u8"}
            return json.dumps(result).encode(), url, 1

        courses, report = collector.collect({"pages": ["PAGEtest"]}, fetch, state)
        self.assertEqual(report["lessons"], 1)
        self.assertEqual(len(courses[0]["lessons"]), 1)
        self.assertTrue(courses[0]["collectionIncomplete"])
        self.assertEqual(state["lessonNextPages"]["VIDAlong"], 2)
        self.assertEqual(report["errors"][0]["page"], 2)
        self.assertEqual(report["errors"][0]["stage"], "lesson-page")

    def test_partial_course_refresh_keeps_only_fresh_prior_unseen_lessons(self):
        with tempfile.TemporaryDirectory() as root, patch.object(module, "probe", return_value={
                "url": "https://example.org/a.mp4", "latencyMs": 5,
                "verification": "bounded-video-frame",
                "checkedAt": module.now().isoformat(),
                "validUntil": (module.now() + dt.timedelta(hours=1)).isoformat()}):
            output = Path(root)
            module.publish({"courses": [self.course()]}, output)
            current = {**self.course(), "collectionIncomplete": True,
                       "lessons": [{"id": "two", "title": "Lesson 2", "candidates": []}]}
            module.publish({"courses": [current]}, output)
            course = json.loads((output / "education.json").read_text(encoding="utf-8"))["courses"][0]
            lessons = json.loads((output / course["lessonsUrl"]).read_text(encoding="utf-8"))["lessons"]
            self.assertEqual({row["id"] for row in lessons}, {"one"})
            self.assertEqual(course["playableCount"], 1)
            self.assertNotIn("collectionIncomplete", course)
            prior = next(row for row in lessons if row["id"] == "one")
            prior["media"][0]["validUntil"] = (module.now() - dt.timedelta(hours=1)).isoformat()
            module.atomic(output / course["lessonsUrl"], {"lessons": lessons})
            module.publish({"courses": [current]}, output)
            self.assertEqual(json.loads(
                (output / "education.json").read_text(encoding="utf-8"))["courses"], [])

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
                        "checkedAt": module.now().isoformat(),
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
                "checkedAt": module.now().isoformat(),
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
                "checkedAt": module.now().isoformat(),
                "validUntil": (module.now() + dt.timedelta(hours=1)).isoformat()}) as probe:
            output = Path(root)
            module.publish({"courses": [self.course()]}, output)
            module.publish({"courses": [self.course()]}, output)
            self.assertEqual(probe.call_count, 1)

    def test_changed_headers_require_reprobe(self):
        with tempfile.TemporaryDirectory() as root, patch.object(module, "probe", return_value={
                "url": "https://example.org/a.mp4", "latencyMs": 5,
                "verification": "bounded-video-frame",
                "checkedAt": module.now().isoformat(),
                "validUntil": (module.now() + dt.timedelta(hours=1)).isoformat()}) as probe:
            output = Path(root)
            module.publish({"courses": [self.course()]}, output)
            changed = self.course()
            changed["lessons"][0]["candidates"][0]["headers"] = {"Referer": "https://example.org/"}
            module.publish({"courses": [changed]}, output)
            self.assertEqual(probe.call_count, 2)

    def test_only_verified_media_is_fresh(self):
        deadline = (module.now() + dt.timedelta(hours=1)).isoformat()
        checked = (module.now() - dt.timedelta(minutes=1)).isoformat()
        self.assertFalse(module._media_is_fresh({"validUntil": deadline}))
        self.assertFalse(module._media_is_fresh({
            "validUntil": deadline, "verification": "metadata-only"}))
        self.assertTrue(module._media_is_fresh({
            "validUntil": deadline, "checkedAt": checked, "verification": "bounded-video-frame"}))
        for invalid in ("", "invalid", "2026-01-01T00:00:00",
                        (module.now() + dt.timedelta(minutes=1)).isoformat()):
            self.assertFalse(module._media_is_fresh({
                "validUntil": deadline, "checkedAt": invalid,
                "verification": "bounded-video-frame"}))
        self.assertFalse(module._media_is_fresh({
            "validUntil": deadline, "checkedAt": checked,
            "verification": "bounded-video-frame", "encrypt": True}))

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
            index = json.loads((Path(root) / "education.json").read_text(encoding="utf-8"))
            self.assertEqual(index["courses"], [])
            self.assertTrue(index["schoolYears"])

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
                "checkedAt": module.now().isoformat(),
                "validUntil": (module.now() + dt.timedelta(hours=1)).isoformat()}):
            module.publish({"courses": [self.course()]}, Path(root))
            index = json.loads((Path(root) / "education.json").read_text(encoding="utf-8"))
            self.assertEqual(index["courses"][0]["playableCount"], 1)
            matches = json.loads((Path(root) / "lesson-matches.json").read_text(encoding="utf-8"))
            self.assertEqual(matches["mediaAssociations"], [])
            self.assertEqual(matches["reviewedAssociations"], [])
            self.assertEqual(matches["rejectedMappings"], [])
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
            self.assertEqual(index["courses"], [])

    def test_expiring_success_is_prioritized_for_refresh(self):
        with tempfile.TemporaryDirectory() as root:
            output = Path(root)
            module.atomic(output / "education.json", {"courses": [
                {"id": "smartedu:one", "playableCount": 1, "lessonsUrl": "one.json"}]})
            module.atomic(output / "one.json", {"lessons": [{"id": "lesson", "media": [
                {"validUntil": (module.now() + dt.timedelta(hours=1)).isoformat()}]}]})
            checkpoint = {"one": "same", "_attempts": {"one": 123},
                          "_details": {"one": {"done": ["lesson", "other"],
                                               "attempts": {"lesson": 1, "other": 2}}}}
            module.refresh_due(checkpoint, output)
            self.assertNotIn("one", checkpoint)
            self.assertEqual(checkpoint["_attempts"]["one"], -1)
            self.assertEqual(checkpoint["_details"]["one"]["done"], ["other"])
            self.assertEqual(checkpoint["_details"]["one"]["attempts"], {"other": 2})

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

    def test_zero_playable_publishes_framework_without_courses(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)
            with patch.object(module, "probe", side_effect=ValueError("unavailable")):
                module.publish({"courses": [self.course()], "requirePlayable": True}, path)
            self.assertTrue((path / "education.json").exists())
            self.assertTrue((path / "catalog-state.json").exists())
            self.assertEqual(json.loads((path / "status.json").read_text())["publication"], "ready-empty")
            self.assertEqual(json.loads((path / "education.json").read_text(encoding="utf-8"))["courses"], [])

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
            self.assertEqual(index["courses"], [])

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

    def test_explicit_encryption_flags_exclude_only_affected_candidates(self):
        from media import candidates, protected
        for key in ("encrypt", "encrypted", "encryption"):
            for flag in (True, 1, "true", "1", "drm"):
                with self.subTest(key=key, flag=flag):
                    blocked = {key: flag, "urls": ["https://example.org/private.m3u8"]}
                    public = {"encrypt": False, "urls": ["https://example.org/public.m3u8"]}
                    self.assertTrue(protected(blocked))
                    self.assertFalse(protected(public))
                    self.assertEqual([item["url"] for item in candidates([blocked, public])],
                                     ["https://example.org/public.m3u8"])
                    with patch.object(module, "probe") as probe:
                        with self.assertRaisesRegex(ValueError, "Protected media"):
                            module.verified_candidate(blocked, {})
                        probe.assert_not_called()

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
        courses, report = collect({"batchSize": 1}, fetch)
        self.assertEqual(report["completed"], 1)
        self.assertEqual(report["incomplete"], 0)
        self.assertEqual(report["failed"], 0)
        self.assertEqual(report["remaining"], 0)
        self.assertEqual(courses[0]["lessons"][0]["candidates"][0]["url"],
                         "https://example.org/public.mp4")
        self.assertEqual(report["detailOutcomes"]["publicDetailCandidates"], 1)
        checkpoint = {}
        courses, report = collect({"batchSize": 1, "detailRequestsPerCourse": 0}, fetch, checkpoint)
        self.assertEqual(report["completed"], 0)
        self.assertEqual(report["incomplete"], 1)
        self.assertEqual(report["remaining"], 1)
        self.assertNotIn(ident, checkpoint)
        self.assertIn(ident, checkpoint["_attempts"])
        self.assertIn("deferred", courses[0]["lessons"][0]["discoveryErrors"][0])
        checkpoint = {}
        def unavailable_detail(url):
            if "/resources/details/" in url:
                raise TimeoutError("detail timed out")
            return fetch(url)
        courses, report = collect({"batchSize": 1}, unavailable_detail, checkpoint)
        self.assertEqual(report["completed"], 0)
        self.assertEqual(report["remaining"], 1)
        self.assertNotIn(ident, checkpoint)
        self.assertIn("detail timed out", courses[0]["lessons"][0]["discoveryErrors"][0])
        self.assertEqual(report["detailOutcomes"]["detailFailures"], 1)
        self.assertEqual(module.failure_code(["Public lesson detail: timed out"], 0),
                         "detail-timeout")
        def login_detail(url):
            if "/resources/details/" in url:
                return json.dumps({"relations": {"national_course_resource": [{
                    **video, "requiresLogin": True,
                    "ti_items": [{"ti_storages": ["https://example.org/private.mp4"]}]
                }]}}).encode(), url, 1
            return fetch(url)
        courses, report = collect({"batchSize": 1}, login_detail)
        self.assertEqual(courses[0]["lessons"][0]["candidates"], [])
        self.assertIn("authorized playback",
                      courses[0]["lessons"][0]["discoveryErrors"][0])

    def test_mixed_public_relations_query_both_advertised_sections(self):
        from smartedu import collect, BASE
        video = {"resource_type_code": "micro_lesson_video", "ti_items": []}
        documents = {
            BASE + "/ndrs/national_lesson/teachingmaterials/version/data_version.json":
                {"urls": [BASE + "/catalog.json"]},
            BASE + "/catalog.json": [{"id": "book", "title": "Book", "status": "ONLINE",
                "tag_list": [{"tag_dimension_id": "zxxxd", "tag_name": "小学"}]}],
            BASE + "/ndrs/national_lesson/teachingmaterials/book/resources/parts.json":
                [BASE + "/lessons.json"],
            BASE + "/ndrv2/national_lesson/trees/book.json": [],
            BASE + "/lessons.json": [{"id": "lesson", "title": "Lesson", "status": "ONLINE",
                "relations": {"national_course_resource": [video], "course_resource": [video]}}],
            BASE + "/ndrv2/national_lesson/resources/details/lesson.json": {"relations": {}},
            BASE + "/ndrv2/resources/lesson.json": {"relations": {"course_resource": [{
                **video, "ti_items": [{"ti_storages": ["https://example.org/public.mp4"]}]}]}},
        }
        visited = []
        def fetch(url):
            visited.append(url)
            return json.dumps(documents[url]).encode(), url, 1
        courses, report = collect({"batchSize": 1}, fetch)
        lesson = courses[0]["lessons"][0]
        self.assertEqual(lesson["candidates"][0]["url"], "https://example.org/public.mp4")
        self.assertEqual(lesson["sourceUrl"], BASE + "/ndrv2/resources/lesson.json")
        self.assertIn(BASE + "/ndrv2/national_lesson/resources/details/lesson.json", visited)
        self.assertEqual(report["completed"], 1)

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
        _, report = collect({"batchSize": 1}, fetch, checkpoint)
        self.assertEqual(report["completed"], 0)
        self.assertEqual(report["failed"], 1)
        self.assertEqual(report["incomplete"], 0)
        self.assertEqual(report["remaining"], 2)
        collect({"batchSize": 1}, fetch, checkpoint)
        self.assertIn("/b/", requested[0])
        self.assertTrue(any("/a/" in url for url in requested[1:]))

    def test_detail_budget_resumes_and_failed_lesson_does_not_starve_later_lessons(self):
        from smartedu import collect, BASE
        shard, lesson_shard = BASE + "/catalog.json", BASE + "/lessons.json"
        raw = {"id": "book", "title": "Book", "status": "ONLINE",
               "update_time": "one",
               "tag_list": [{"tag_dimension_id": "zxxxd", "tag_name": "小学"}]}
        video = {"resource_type_code": "micro_lesson_video", "ti_items": []}
        documents = {
            BASE + "/ndrs/national_lesson/teachingmaterials/version/data_version.json": {"urls": [shard]},
            shard: [raw],
            BASE + "/ndrs/national_lesson/teachingmaterials/book/resources/parts.json": [lesson_shard],
            BASE + "/ndrv2/national_lesson/trees/book.json": [],
            lesson_shard: [{"id": ident, "title": ident, "status": "ONLINE",
                            "relations": {"national_course_resource": [video]}}
                           for ident in ("a", "b", "c")]}
        requested = []
        def fetch(url):
            if "/resources/details/" in url:
                requested.append(url.rsplit("/", 1)[-1][:-5])
                if requested[-1] == "a":
                    raise ValueError("detail unavailable")
                return b'{"relations":{}}', url, 1
            return json.dumps(documents[url]).encode(), url, 1
        checkpoint = {}
        options = {"batchSize": 1, "detailRequestsPerCourse": 1}
        for _ in range(3):
            courses, report = collect(options, fetch, checkpoint)
            checkpoint = json.loads(json.dumps(checkpoint))
        self.assertEqual(requested, ["a", "b", "c"])
        self.assertEqual([lesson["id"] for lesson in courses[0]["lessons"]], ["a", "b", "c"])
        self.assertEqual(report["completed"], 0)
        self.assertEqual(report["remaining"], 1)
        self.assertFalse(courses[0]["lessons"][1]["detailDeferred"])
        self.assertIn("No explicit public media URL",
                      courses[0]["lessons"][1]["discoveryErrors"][0])
        raw["update_time"] = "two"
        collect(options, fetch, checkpoint)
        self.assertEqual(requested[-1], "a")

    def test_deferred_detail_preserves_only_fresh_same_revision_media(self):
        with tempfile.TemporaryDirectory() as root, patch.object(module, "probe", return_value={
                "url": "https://example.org/a.mp4", "latencyMs": 5,
                "verification": "bounded-video-frame",
                "checkedAt": module.now().isoformat(),
                "validUntil": (module.now() + dt.timedelta(hours=1)).isoformat()}):
            output = Path(root)
            course = {**self.course(), "sourceRevision": "one"}
            module.publish({"courses": [course]}, output)
            course["lessons"][0].update(candidates=[], detailDeferred=True)
            module.publish({"courses": [course]}, output)
            row = json.loads((output / "education.json").read_text(encoding="utf-8"))["courses"][0]
            self.assertEqual(row["playableCount"], 1)
            course["sourceRevision"] = "two"
            module.publish({"courses": [course]}, output)
            self.assertEqual(json.loads((output / "education.json").read_text(encoding="utf-8"))["courses"], [])

    def test_playable_projection_excludes_empty_lessons_and_separates_route_updates(self):
        media = {"url": "https://example.org/a.mp4", "latencyMs": 5,
                 "verification": "bounded-video-frame", "checkedAt": module.now().isoformat(),
                 "validUntil": (module.now() + dt.timedelta(hours=1)).isoformat()}
        with tempfile.TemporaryDirectory() as root, patch.object(module, "probe", return_value=media):
            output = Path(root)
            course = self.course()
            course["lessons"].append({"id": "empty", "title": "Empty", "candidates": []})
            module.publish({"courses": [course]}, output)
            index = json.loads((output / "education.json").read_text(encoding="utf-8"))
            row = index["courses"][0]
            self.assertEqual(row["lessonCount"], 1)
            document = json.loads((output / row["lessonsUrl"]).read_text(encoding="utf-8"))
            self.assertEqual([lesson["id"] for lesson in document["lessons"]], ["one"])
            self.assertNotIn("curriculum", document)
            delta = json.loads((output / "playable-delta.json").read_text(encoding="utf-8"))
            self.assertEqual(len(delta["added"]), 1)
            module.publish({"courses": [course]}, output)
            delta = json.loads((output / "playable-delta.json").read_text(encoding="utf-8"))
            self.assertEqual(delta["added"], [])
        from playable_catalog import difference
        before = {"key": {"course": "a", "lesson": "b", "routes": ["old"]}}
        after = {"key": {"course": "a", "lesson": "b", "routes": ["new"]}}
        delta = difference(before, after)
        self.assertEqual(delta["added"], [])
        self.assertEqual(len(delta["routeUpdated"]), 1)

    def test_completed_empty_public_detail_is_not_misreported_as_deferred(self):
        from smartedu import collect, BASE
        shard, lessons_url = BASE + "/catalog.json", BASE + "/lessons.json"
        ident = "empty-public-detail"
        raw = {"id": ident, "title": "Book", "status": "ONLINE",
               "tag_list": [{"tag_dimension_id": "zxxxd", "tag_name": "小学"}]}
        video = {"resource_type_code": "micro_lesson_video", "ti_items": []}
        documents = {
            BASE + "/ndrs/national_lesson/teachingmaterials/version/data_version.json": {"urls": [shard]},
            shard: [raw],
            BASE + f"/ndrs/national_lesson/teachingmaterials/{ident}/resources/parts.json": [lessons_url],
            BASE + f"/ndrv2/national_lesson/trees/{ident}.json": [],
            lessons_url: [{"id": "empty", "title": "Empty", "status": "ONLINE",
                           "relations": {"national_course_resource": [video]}}],
            BASE + "/ndrv2/national_lesson/resources/details/empty.json": {"relations": {}},
        }
        def fetch(url):
            return json.dumps(documents[url]).encode(), url, 1
        checkpoint = {}
        options = {"batchSize": 1, "detailRequestsPerCourse": 1}
        documents[lessons_url].append({
            "id": "later", "title": "Later", "status": "ONLINE",
            "relations": {"national_course_resource": [video]}})
        documents[BASE + "/ndrv2/national_lesson/resources/details/later.json"] = {"relations": {}}
        courses, first = collect(options, fetch, checkpoint)
        self.assertEqual(first["completed"], 0)
        self.assertEqual(first["detailOutcomes"]["noExplicitPublicMedia"], 1)
        courses, second = collect(options, fetch, checkpoint)
        lesson = courses[0]["lessons"][0]
        self.assertFalse(lesson["detailDeferred"])
        self.assertIn("No explicit public media URL", lesson["discoveryErrors"][0])
        self.assertEqual(second["detailOutcomes"]["deferred"], 0)
        self.assertEqual(second["detailOutcomes"]["noExplicitPublicMedia"], 2)
        self.assertEqual(second["completed"], 1)
        checkpoint = {}
        documents[BASE + "/ndrv2/national_lesson/resources/details/empty.json"] = {
            "relations": {"national_course_resource": [{
                **video, "requiresLogin": True}]}}
        collect(options, fetch, checkpoint)
        checkpoint = json.loads(json.dumps(checkpoint))
        courses, third = collect(options, fetch, checkpoint)
        lesson = courses[0]["lessons"][0]
        self.assertFalse(lesson["detailDeferred"])
        self.assertEqual(lesson["candidates"], [])
        self.assertIn("Protected media requires", lesson["discoveryErrors"][0])
        self.assertEqual(third["detailOutcomes"]["protected"], 1)
        checkpoint = {}
        documents[BASE + "/ndrv2/national_lesson/resources/details/empty.json"] = {
            "relations": {"national_course_resource": [{
                **video, "ti_items": [{"ti_storages": ["https://example.org/public.mp4"]}]}]}}
        courses, _ = collect(options, fetch, checkpoint)
        self.assertTrue(courses[0]["lessons"][0]["candidates"])
        self.assertNotIn("empty", checkpoint["_details"][ident]["done"])
        collect(options, fetch, checkpoint)
        courses, _ = collect(options, fetch, checkpoint)
        self.assertTrue(courses[0]["lessons"][0]["candidates"])


if __name__ == "__main__":
    unittest.main()
