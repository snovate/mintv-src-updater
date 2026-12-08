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

    def test_native_filters_create_executable_fixed_category_routes(self):
        site = {"xmintvCategories": [
            {"type_id": "3", "type_name": "电视剧", "xmintvMediaKind": "series",
             "filters": [{"key": "class", "name": "题材",
                          "value": [{"n": "武侠", "v": "wuxia"},
                                    {"n": "历史", "v": "history"}]}]},
        ]}
        routes = vod_wire.build_routes(site)
        names = {
            (vod_wire.DIRECTORIES[row["g"]][1][row["c"]], row["f"][0]["v"])
            for row in routes if row.get("f")
        }
        self.assertIn(("武侠", "wuxia"), names)
        self.assertIn(("历史", "history"), names)

    def test_server_routes_are_emitted_and_unavailable_diagnostics_are_not(self):
        packed = vod_wire.compact({"sites": [{
            "key": "fast", "name": "Fast", "type": 0, "api": "https://example.test",
            "xmintvCategories": [{"type_id": "1", "type_name": "武侠",
                                  "xmintvMediaKind": "series"}],
        }]})
        self.assertTrue(packed["sites"][0]["routes"])
        self.assertNotIn("xmintvUpdaterValidatedAt", packed["sites"][0])


if __name__ == "__main__":
    unittest.main()
