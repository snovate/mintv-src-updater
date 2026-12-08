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

    def test_native_filters_create_executable_fixed_category_routes(self):
        site = {"xmintvCategories": [
            {"type_id": "3", "type_name": "电视剧", "xmintvMediaKind": "series",
             "filters": [{"key": "class", "name": "题材",
                          "value": [{"n": "武侠", "v": "wuxia"},
                                    {"n": "历史", "v": "history"}]}]},
        ]}
        routes = vod_wire.build_routes(site)
        names = {
            (vod_wire.DIRECTORIES[row["group"]][1][row["category"]],
             row["filters"][0]["value"])
            for row in routes if row.get("filters")
        }
        self.assertIn(("武侠", "wuxia"), names)
        self.assertIn(("历史", "history"), names)
        filtered = next(row for row in routes if row.get("filters")
                        and row["filters"][0]["value"] == "wuxia")
        self.assertEqual(0, filtered["match"])

    def test_native_id_is_authoritative_but_sampled_genre_route_is_marked_for_item_check(self):
        site = {"xmintvCategories": [
            {"type_id": "3", "type_name": "电视剧", "xmintvMediaKind": "series",
             "xmintvLocalGenre": "武侠"},
            {"type_id": "4", "type_name": "武侠剧", "xmintvMediaKind": "series",
             "xmintvGenres": ["武侠"]},
        ]}
        routes = vod_wire.build_routes(site)
        wuxia = [row for row in routes
                 if vod_wire.DIRECTORIES[row["group"]][1][row["category"]] == "武侠"]
        self.assertEqual({("3", 1), ("4", 0)},
                         {(row["id"], row["match"]) for row in wuxia})
        self.assertTrue(all(len(key) <= 12 for row in routes for key in row))

    def test_server_routes_are_emitted_and_unavailable_diagnostics_are_not(self):
        packed = vod_wire.compact({"sites": [{
            "key": "fast", "name": "Fast", "type": 0, "api": "https://example.test",
            "xmintvCategories": [{"type_id": "1", "type_name": "武侠",
                                  "xmintvMediaKind": "series"}],
        }]})
        self.assertTrue(packed["sites"][0]["routes"])
        self.assertNotIn("xmintvUpdaterValidatedAt", packed["sites"][0])

    def test_previous_short_compact_snapshot_migrates_to_one_canonical_shape(self):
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
        self.assertEqual(2, route["group"])
        self.assertEqual("7", route["id"])
        self.assertEqual("class", route["filters"][0]["key"])
        self.assertEqual("wuxia", route["filters"][0]["value"])
        self.assertFalse(any(key in route for key in ("g", "c", "i", "f")))


if __name__ == "__main__":
    unittest.main()
