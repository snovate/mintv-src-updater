import unittest
import vod_wire as wire


class MembershipTests(unittest.TestCase):
    def pack(self, rows, mode=0):
        result = wire.compact({"sites": [{"key": "one", "api": "https://example.test/api",
                                         "xmintvCategories": rows}]}, mode)
        wire.validate(result)
        return {c["id"]: c for c in result["sites"][0]["cats"]}

    def test_order_and_stable_identity(self):
        self.assertEqual(["灾难", "历史", "古装", "犯罪", "奇幻", "悬疑",
                          "动作", "喜剧", "爱情", "科幻", "恐怖", "剧情", "战争"],
                         wire.DIRECTORIES[1][1])
        cats = self.pack([{"type_id": "f", "type_name": "电影"},
                          {"type_id": "7", "type_name": "喜剧片", "type_pid": "f",
                           "xmintvMediaKind": "series"},
                          {"type_id": "8", "type_name": "剧情片", "type_pid": "f"}])
        self.assertEqual("movie", cats["7"]["mkind"])
        self.assertIn("film/喜剧", cats["7"]["fixed"])
        self.assertNotIn("general/电视剧", cats["8"]["fixed"])

    def test_adult_parent_inheritance_and_retention(self):
        cats = self.pack([{"type_id": "1", "type_name": "成人动漫"},
                          {"type_id": "2", "type_name": "日本动漫", "type_pid": "1"},
                          {"type_id": "3", "type_name": "剧情片"}])
        self.assertEqual("adult", cats["2"]["rate"])
        self.assertIn("anime/日本", cats["2"]["fixed"])
        self.assertEqual("noadult", cats["3"]["rate"])
        self.assertEqual(3, len(cats))

    def test_short_is_not_series_and_modes_share_tree(self):
        rows = [{"type_id": "s", "type_name": "短剧"},
                {"type_id": "a", "type_name": "古装仙侠", "type_pid": "s"},
                {"type_id": "b", "type_name": "现代都市", "type_pid": "s"}]
        cats = self.pack(rows)
        self.assertEqual(cats, self.pack(rows, 1))
        self.assertIn("short/古装仙侠", cats["a"]["fixed"])
        self.assertIn("general/短剧", cats["a"]["fixed"])
        self.assertNotIn("general/电视剧", cats["a"]["fixed"])
        self.assertEqual([], cats["s"].get("fixed", []))

    def test_regions_do_not_duplicate_joint_categories(self):
        cats = self.pack([{"type_id": "1", "type_name": "日本剧"},
                          {"type_id": "2", "type_name": "日韩剧"},
                          {"type_id": "3", "type_name": "韩国综艺"},
                          {"type_id": "4", "type_name": "日韩动漫"}])
        self.assertIn("drama-region/日本", cats["1"]["fixed"])
        self.assertIn("drama-region/日韩", cats["2"]["fixed"])
        self.assertNotIn("drama-region/日本", cats["2"]["fixed"])
        self.assertIn("variety/韩国", cats["3"]["fixed"])
        self.assertIn("anime/日韩", cats["4"]["fixed"])

    def test_documentary_uses_native_children_without_inventing_genres(self):
        cats = self.pack([{"type_id": "d", "type_name": "纪录片"},
                          {"type_id": "h", "type_name": "历史", "type_pid": "d"}])
        self.assertEqual(["general/全部", "general/纪录片", "documentary/全部"],
                         cats["h"]["fixed"])
        self.assertEqual([], cats["d"].get("fixed", []))

    def test_other_short_category_keeps_its_native_membership(self):
        cats = self.pack([{"type_id": "5", "type_name": "短剧"},
                          {"type_id": "599", "type_name": "其他短剧", "type_pid": "5"}])
        self.assertIn("short/其他短剧", cats["599"]["fixed"])
