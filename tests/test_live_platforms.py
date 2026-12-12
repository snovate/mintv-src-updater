import copy
import unittest
import live_platforms as live


def rule():
    return {"hosts": ["api.example.com"], "rooms": {
        "steps": [{"url": "https://api.example.com/rooms?page=${page}"}],
        "list": "rp.list", "fields": {"id": "rid", "title": "name"},
        "pagination": {"mode": "page", "size": 20, "more": "hasMore"}}}


class LivePlatformsTests(unittest.TestCase):
    def test_new_platform_is_enabled_by_data_only_rule(self):
        rows = live.normalize({"platforms": [{"id": "new", "name": "New",
            "url": "https://example.com", "connector": {"type": "rules", "rule": rule()}}]})
        self.assertTrue(rows[0]["enabled"])
        self.assertEqual(["rooms"], rows[0]["capabilities"])
        live.validate_manifest({"items": rows})

    def test_native_inventory_has_exactly_34_unique_platforms(self):
        self.assertEqual(34, len(live.NATIVE_IDS))
        rows = live.normalize({"platforms": [{"id": pid, "name": pid, "url": "https://example.com"}
                                           for pid in live.NATIVE_IDS]})
        self.assertEqual(34, len(rows))
        self.assertFalse(next(row for row in rows if row["id"] == "kick")["enabled"])

    def test_duplicate_identity_has_one_entry_and_conflicting_connector_rejected(self):
        item = {"id": "huya", "name": "Huya", "url": "https://huya.com"}
        rows = live.normalize({"platforms": [item], "platformDiscoveries": [item | {"url": "https://www.huya.com"}]})
        self.assertEqual(1, len(rows))
        self.assertEqual(2, len(rows[0]["entries"]))
        with self.assertRaises(ValueError):
            live.normalize({"platforms": [item, item | {"connector": {"type": "pending"}}]})

    def test_empty_manifest_and_explicit_disable_are_valid(self):
        live.validate_manifest({"items": []})
        rows = live.normalize({"platforms": [{"id": "huya", "name": "Huya",
            "url": "https://huya.com", "enabled": False}]})
        self.assertFalse(rows[0]["enabled"])
        live.validate_manifest({"items": rows})

    def test_broken_rules_rejected_before_publish(self):
        for mutation in ("host", "field", "mode", "steps", "transform"):
            broken = copy.deepcopy(rule())
            if mutation == "host": broken["rooms"]["steps"][0]["url"] = "https://evil.example/rooms"
            if mutation == "field": del broken["rooms"]["fields"]["id"]
            if mutation == "mode": broken["rooms"]["pagination"]["mode"] = "script"
            if mutation == "steps": broken["rooms"]["steps"] *= 5
            if mutation == "transform": broken["rooms"]["fields"]["id"] = {"path": "id", "transform": "eval"}
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                live.validate_rule(broken)

    def test_directory_probe_checks_paths_and_identity(self):
        counts = live.inspect_directory(rule(), lambda *args: {"rp": {"list": [{"rid": "7", "name": "Live"}]}})
        self.assertEqual({"rooms": 1}, counts)
        with self.assertRaises(ValueError):
            live.inspect_directory(rule(), lambda *args: {"rp": {"list": [{"name": "Live"}]}})
        with self.assertRaises(ValueError):
            live.inspect_directory(rule(), lambda *args: {"rooms": []})

    def test_real_platform_example_is_valid_but_not_enabled_by_default(self):
        import json
        from pathlib import Path
        examples = json.loads((Path(__file__).resolve().parents[1] / "live-rule-examples.json").read_text(encoding="utf-8"))
        rows = live.normalize({"platforms": examples["items"]})
        self.assertFalse(rows[0]["enabled"])
        self.assertEqual(["rooms", "play"], rows[0]["capabilities"])

    def test_address_discovery_exact_matching_and_source_separation(self):
        config = {"platforms": [{"id": "huya", "name": "Huya", "url": "https://www.huya.com/"}],
                  "platformDiscoveries": ["https://www.huya.com/123#player",
                      "https://unknown.example/category/music", "https://cdn.example/live.flv",
                      "https://cdn.example/tv.m3u", "https://new.example/"],
                  "platformRules": [{"id": "new", "name": "New", "matchHosts": ["new.example"], "rule": rule()}]}
        expanded, excluded = live.prepare_discoveries(config)
        rows = live.normalize(expanded)
        self.assertEqual(3, len(rows))
        self.assertEqual(2, len(excluded))
        huya = next(row for row in rows if row["id"] == "huya")
        self.assertEqual(2, len(huya["entries"]))
        self.assertIn({"url": "https://www.huya.com/123", "kind": "room"}, huya["entryTypes"])
        self.assertEqual("rules", next(row for row in rows if row["id"] == "new")["connector"]["type"])
        pending = next(row for row in rows if row["name"] == "unknown.example")
        self.assertFalse(pending["enabled"])
        self.assertEqual("pending", pending["connector"]["type"])
        # Revalidating/publishing must preserve all discovered entry URLs.
        self.assertEqual(huya["entries"], live.normalize({"platforms": rows})[0]["entries"])

    def test_play_sample_is_required_and_checked_before_rule_activation(self):
        value = rule()
        value["play"] = {"steps": [{"url": "https://api.example.com/play/${room}",
                                    "checks": {"id": "${room}"}}],
                         "list": "streams", "fields": {"url": "url", "expiresAt": "expiresAt"}}
        def request(url, *args):
            if "/play/" in url:
                return {"id": "7", "streams": [{"url": "https://cdn.example/live.m3u8",
                                               "expiresAt": 4102444800000}]}
            return {"rp": {"list": [{"rid": "7", "name": "Live"}]}}
        self.assertEqual({"rooms": 1, "play": 1}, live.inspect_directory(value, request))
        with self.assertRaises(ValueError):
            live.inspect_directory(value, lambda *args: {"rp": {"list": []}})
        with self.assertRaises(ValueError):
            live.inspect_directory(value, lambda *args: {"id": "other", "streams": []}, "7")
