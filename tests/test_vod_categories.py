"""VOD category metadata checks, independent of television probe changes."""
import unittest
from unittest import mock
from test_update_sources import UPDATER


class VodCategoryTests(unittest.TestCase):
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
        self.assertEqual("verified", site["xmintvCategoryState"])
        self.assertTrue(site["xmintvCategoryCheckedAt"])
