import unittest

import vod_wire


class VodWireTests(unittest.TestCase):
    def test_compact_contract_limits_all_keys_and_preserves_rating(self):
        source = {
            "key": "fast",
            "name": "Fast API",
            "type": 0,
            "api": "https://example.test/api.php",
            "searchable": 1,
            "quickSearch": 1,
            "contentRating": "noadult",
            "xmintvUpdaterProbeMs": 19,
            "xmintvCategoryState": "content-verified",
            "xmintvCategories": [
                {"type_id": "3", "type_name": "电视剧", "xmintvMediaKind": "series",
                 "xmintvGenres": ["武侠", "历史"],
                 "filters": [{"key": "class", "name": "题材",
                              "value": [{"n": "武侠", "v": "wuxia"},
                                        {"n": "历史", "v": "history"}]}]},
            ],
        }
        packed = vod_wire.compact({"spider": "", "sites": [source]}, 0)
        vod_wire.validate(packed)
        self.assertEqual(0, packed["mode"])
        self.assertEqual("noadult", packed["sites"][0]["rate"])
        self.assertNotIn("xmintvCategoryState", packed["sites"][0])
        self.assertTrue(all(len(key) <= 12 for key in vod_wire._all_keys(packed)))
        expanded = vod_wire.expand(packed)
        self.assertEqual("noadult", expanded["sites"][0]["contentRating"])
        self.assertEqual("电视剧", expanded["sites"][0]["xmintvCategories"][0]["type_name"])
        category = packed["sites"][0]["cats"][0]
        self.assertEqual("3", category["id"])
        self.assertEqual("电视剧", category["name"])
        self.assertEqual("series", category["mkind"])
        self.assertEqual(["武侠", "历史"], category["genres"])
        self.assertFalse(any(key in category for key in ("i", "n", "p", "k", "g")))

    def test_native_child_category_ids_map_by_media_parent(self):
        site = {"xmintvCategories": [
            {"type_id": "1", "type_name": "电影"},
            {"type_id": "11", "type_name": "历史片", "type_pid": "1"},
            {"type_id": "2", "type_name": "电视剧"},
            {"type_id": "21", "type_name": "历史剧", "type_pid": "2"},
            {"type_id": "22", "type_name": "武侠剧", "type_pid": "2"},
        ]}
        routes = vod_wire.build_routes(site)
        mapped = {
            (vod_wire.DIRECTORIES[row["group"]][1][row["category"]], row["id"])
            for row in routes
        }
        self.assertIn(("历史", "11"), mapped)
        self.assertIn(("历史", "21"), mapped)
        self.assertIn(("武侠", "22"), mapped)
        self.assertNotIn(("历史", "1"), mapped)
        self.assertTrue(all(set(row) == {"group", "category", "id"} for row in routes))

    def test_sampled_genres_cannot_invent_native_category_ids(self):
        site = {"xmintvCategories": [
            {"type_id": "3", "type_name": "电视剧", "xmintvMediaKind": "series",
             "xmintvLocalGenre": "武侠"},
            {"type_id": "4", "type_name": "电视剧", "xmintvMediaKind": "series",
             "xmintvGenres": ["武侠", "历史"]},
        ]}
        routes = vod_wire.build_routes(site)
        categories = {
            vod_wire.DIRECTORIES[row["group"]][1][row["category"]]
            for row in routes
        }
        self.assertNotIn("武侠", categories)
        self.assertNotIn("历史", categories)
        self.assertEqual({"电视剧"}, categories)
        self.assertTrue(all(len(key) <= 12 for row in routes for key in row))
        packed = vod_wire.compact({"sites": [{
            "key": "sample", "api": "https://example.test/api",
            "xmintvCategories": site["xmintvCategories"],
        }]})
        vod_wire.validate(packed)
        self.assertEqual(["4"], [row["id"] for row in packed["sites"][0]["cats"]])
        self.assertFalse(any("localGenre" in row for row in packed["sites"][0]["cats"]))

    def test_server_routes_are_emitted_and_unavailable_diagnostics_are_not(self):
        packed = vod_wire.compact({"sites": [{
            "key": "fast", "name": "Fast", "type": 0, "api": "https://example.test",
            "xmintvCategories": [{"type_id": "1", "type_name": "武侠",
                                  "xmintvMediaKind": "series"}],
        }]})
        self.assertTrue(packed["sites"][0]["routes"])
        self.assertNotIn("xmintvUpdaterValidatedAt", packed["sites"][0])

    def test_previous_snapshot_drops_synthetic_filter_routes_on_migration(self):
        previous = {
            "ver": 2, "spider": "", "sites": [{
                "key": "old", "api": "https://example.test/api",
                "cats": [{"i": "7", "n": "电视剧", "p": "1", "k": "series",
                          "g": ["武侠"],
                          "f": [{"k": "class", "n": "题材",
                                 "v": [{"n": "武侠", "v": "wuxia"}]}]}],
                "routes": [{"g": 2, "c": 2, "i": "7",
                            "f": [{"k": "class", "v": "wuxia"}]}],
            }],
        }
        expanded = vod_wire.expand(previous)
        canonical = vod_wire.compact(expanded)
        category = canonical["sites"][0]["cats"][0]
        route = canonical["sites"][0]["routes"][0]
        self.assertEqual("7", category["id"])
        self.assertEqual("题材", category["filters"][0]["name"])
        self.assertEqual("wuxia", category["filters"][0]["values"][0]["value"])
        self.assertEqual(0, route["group"])
        self.assertEqual(2, route["category"])
        self.assertEqual("7", route["id"])
        self.assertEqual({"group", "category", "id"}, set(route))


if __name__ == "__main__":
    unittest.main()
