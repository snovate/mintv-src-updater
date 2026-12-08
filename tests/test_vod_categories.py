"""VOD category metadata checks, independent of television probe changes."""
import unittest
import json
import os
import tempfile
from pathlib import Path
from unittest import mock
from test_update_sources import UPDATER


class VodCategoryTests(unittest.TestCase):
    def test_xml_retains_real_type_and_genre_without_title_inference(self):
        import vod_categories as v
        payload = '<rss><list><video><id>4</id><tid>12</tid><name>军旅名字</name><type>国产剧</type><class>谍战,刑侦</class></video></list></rss>'.encode()
        item = v.rows(payload)[0]
        self.assertEqual("12", item["type_id"])
        self.assertEqual("国产剧", item["type_name"])
        self.assertEqual(["谍战", "刑侦"], v.genres(item["vod_class"]))
        self.assertNotIn("军旅", v.genres(item["vod_class"]))

    def test_parent_evidence_and_compound_genres_are_normalized_once(self):
        import vod_categories as v
        body = json.dumps({"class": [
            {"id": "30", "name": "短剧"}, {"id": "40", "name": "古装仙侠", "type_pid": "30"},
            {"id": "d", "name": "纪录片"}, {"id": "n", "name": "自然", "type_pid": "d"},
            {"id": "x", "name": "军旅", "type_pid": "y"},
            {"id": "y", "name": "未知", "type_pid": "x"}]}).encode()
        result = {r["type_id"]: r for r in v.categories(body)}
        self.assertEqual("series", result["40"]["xmintvMediaKind"])
        self.assertEqual(["古装", "仙侠"], result["40"]["xmintvGenres"])
        self.assertEqual("documentary", result["n"]["xmintvMediaKind"])
        self.assertNotIn("xmintvMediaKind", result["x"])

    def test_missing_genre_categories_precede_rotation_and_cursor_advances(self):
        import vod_categories as v
        site = {"api": "https://example.com"}
        body = json.dumps({"class": [{"id": str(i), "name": "电影"} for i in range(8)]
                          + [{"id": "rare", "name": "谍战剧"}]}).encode()
        seen = []
        def fetch(url, size, timeout):
            seen.append(url)
            return b'{"list":[]}', 10
        v.probe(site, body, fetch, limit=2)
        self.assertIn("t=rare", seen[0])
        self.assertEqual(2, site["xmintvCategoryCursor"])
        self.assertEqual(1, site["xmintvCategoryRound"])

    def test_native_category_ids_and_names_are_required(self):
        for body in (
            b'{"class":[{"type_id":12,"type_name":"Movie"}]}',
            b'<rss><class><ty id="12">Movie</ty></class></rss>',
        ):
            self.assertEqual("verified", UPDATER.cms_category_state(body))
        for body in (
            b'{"list":[{"vod_id":"1"}]}',
            b'{"class":[{"type_name":"Movie"}]}',
            b'{"class":[{"type_id":"12"}]}',
        ):
            self.assertEqual("missing", UPDATER.cms_category_state(body))
        self.assertEqual("unknown", UPDATER.cms_category_state(b"<html>error"))

    def test_probe_records_category_capability(self):
        site = {"type": 1, "api": "https://example.com/api.php"}
        body = b'{"class":[{"type_id":"12","type_name":"Movie"}]}'
        with mock.patch.object(UPDATER, "fetch", return_value=(body, 123)):
            available, elapsed = UPDATER.probe_site(site)
        self.assertTrue(available)
        self.assertEqual(123, elapsed)
        self.assertEqual("metadata-only", site["xmintvCategoryState"])
        self.assertTrue(site["xmintvCategoryCheckedAt"])

    def test_content_not_category_names_is_required(self):
        import vod_categories
        site = {"api": "https://example.com/api?ac=list&pg=8"}
        metadata = b'{"class":[{"type_id":1,"type_name":"Movie"},{"type_id":2,"type_name":"News"}]}'
        def fetch(url, size, timeout):
            if "t=1" in url:
                return b'{"list":[{"vod_id":4,"vod_name":"Film"}]}', 42
            raise TimeoutError()
        vod_categories.probe(site, metadata, fetch)
        self.assertEqual("content-verified", site["xmintvCategoryState"])
        self.assertEqual(["content", "error"], [r["state"] for r in site["xmintvCategoryChecks"]])
        self.assertEqual(2, len(site["xmintvCategories"]))
        self.assertIn("ac=detail", vod_categories.target(site["api"], 1))
        self.assertNotIn("pg=8", vod_categories.target(site["api"], 1))

    def test_partial_failure_preserves_last_good_evidence(self):
        import vod_categories
        site = {"api": "https://example.com", "xmintvCategoryChecks": [
            {"id": "1", "lastGoodAt": "yesterday", "state": "content"}]}
        with mock.patch.object(vod_categories, "rows", return_value=[]):
            vod_categories.probe(site, b'{"class":[{"id":"1","name":"News"}]}',
                                 lambda *a, **k: (b'{}', 2))
        row = site["xmintvCategoryChecks"][0]
        self.assertEqual("empty", row["state"])
        self.assertEqual("yesterday", row["lastGoodAt"])
        self.assertEqual("metadata-only", site["xmintvCategoryState"])

    def test_sampled_work_genres_do_not_create_native_categories(self):
        import vod_categories
        site = {"api": "https://example.com"}
        metadata = '{"class":[{"type_id":2,"type_name":"国产剧"}]}'.encode()
        payload = '{"list":[{"vod_id":1,"vod_name":"都市故事","type_name":"国产剧","vod_class":"古装,历史"},{"vod_id":2,"vod_name":"仙侠"}]}'.encode()
        vod_categories.probe(site, metadata, lambda *a, **k: (payload, 10))
        self.assertEqual([("2", "国产剧")], [
            (row["type_id"], row["type_name"]) for row in site["xmintvCategories"]
        ])
        self.assertFalse(any(row.get("xmintvLocalGenre")
                             for row in site["xmintvCategories"]))

    def test_adult_items_do_not_verify_an_ordinary_category(self):
        import vod_categories
        site = {"api": "https://example.com", "contentRating": "noadult"}
        vod_categories.probe(site, b'{"class":[{"id":1,"name":"Movie"}]}',
            lambda *a, **k: ('{"list":[{"vod_id":1,"vod_name":"X","type_name":"伦理片"}]}'.encode(), 1))
        self.assertEqual(0, site["xmintvCategoryContentCount"])

    def test_sampling_is_bounded_and_metadata_failure_keeps_mapping(self):
        import vod_categories
        site = {"api": "https://example.com", "xmintvCategories": [
            {"type_id": "last", "type_name": "Movie"}]}
        vod_categories.probe(site, b'{"list":[]}', mock.Mock())
        self.assertEqual("last", site["xmintvCategories"][0]["type_id"])
        body = json.dumps({"class": [{"id": i, "name": str(i)} for i in range(1, 101)]}).encode()
        fetch = mock.Mock(return_value=(b'{"list":[]}', 10))
        vod_categories.probe(site, body, fetch, limit=6)
        self.assertEqual(6, fetch.call_count)
        self.assertEqual(100, len(site["xmintvCategories"]))

    def test_vod_only_never_collects_television_or_live(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = root / "sources.json"
            config.write_text('{"limits":{}}', encoding="utf-8")
            output = root / "output"
            output.mkdir()
            catalog = {"sites": [{"key": "new", "type": 1, "api": "https://example.com"}]}
            with mock.patch.dict(os.environ, {"MINTV_UPDATE_ONLY": "vod"}), \
                    mock.patch.object(UPDATER, "CONFIG", config), \
                    mock.patch.object(UPDATER, "OUTPUT", output), \
                    mock.patch.object(UPDATER, "collect_vod", return_value=(catalog,
                        {"availableCount": 1, "outcome": "partial"})), \
                    mock.patch.object(UPDATER, "collect_playlists") as playlists:
                self.assertEqual(0, UPDATER.main())
                playlists.assert_not_called()
            self.assertEqual({"vod"}, set(json.loads((output / "status.json").read_text())["attempts"]))

    def test_large_metadata_is_trimmed_without_removing_sources(self):
        import vod_categories
        sites = [{"key": str(i), "api": "https://example.com/" + str(i),
                  "xmintvCategories": [{"type_id": str(n), "type_name": "N" * 30}
                                      for n in range(100)]} for i in range(20)]
        vod_categories.fit_metadata(sites, budget=40000)
        self.assertEqual(20, len(sites))
        self.assertTrue(all(site["xmintvCategoryMetadataTruncated"] for site in sites))
        self.assertLess(len(json.dumps({"sites": sites}, indent=2).encode()), 40000)

    def test_ignored_category_parameter_does_not_verify_unrelated_rows(self):
        import vod_categories
        native = [{"type_id": "1", "type_name": "Movie"},
                  {"type_id": "2", "type_name": "Action", "type_pid": "1"},
                  {"type_id": "3", "type_name": "News"}]
        content = [{"vod_id": 4, "vod_name": "Film", "type_id": "2"}]
        self.assertEqual(content, vod_categories.matching_rows(content, native[0], native))
        self.assertEqual([], vod_categories.matching_rows(content, native[2], native))
