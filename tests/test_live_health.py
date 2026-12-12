import copy
import unittest
import live_health as health


class LiveHealthTests(unittest.TestCase):
    def setUp(self):
        self.rows = [dict(id="huya", enabled=True)]

    def sample(self, at, result="fail", adapter="adapter"):
        return dict(platforms=[dict(id="huya", checkedAt=at, adapterVersion=adapter,
                    detectorVersion="detector", region="test", reason="PROBE",
                    capabilities={key: result for key in health.CHECKS})])

    def round(self, at, result="fail", previous=None, adapter="adapter"):
        return health.attach(self.rows, self.sample(at, result, adapter), previous, now=at)

    def test_three_failures_then_recovery(self):
        previous = None
        for at in (100, 200, 300):
            rows = self.round(at, previous=previous)
            previous = {"items": rows}
        self.assertEqual("temporarily_unavailable", rows[0]["health"]["state"])
        self.assertEqual(3, rows[0]["health"]["consecutiveFailures"])
        recovered = self.round(400, "ok", previous)[0]["health"]
        self.assertEqual("available", recovered["state"])
        self.assertEqual(0, recovered["consecutiveFailures"])
        self.assertEqual(1, recovered["consecutiveSuccesses"])

    def test_same_report_does_not_increment(self):
        first = self.round(100)
        repeated = self.round(100, previous={"items": first})
        self.assertEqual(first, repeated)

    def test_expiry_fallback_missing_and_invalid_cache(self):
        previous = {"items": self.round(100, "ok")}
        self.assertEqual("unverified", health.attach(self.rows, previous=previous, now=30000)[0]["health"]["state"])
        self.assertEqual("unverified", health.attach(self.rows, now=100)[0]["health"]["state"])
        previous["items"][0]["health"]["expiresAt"] = -1
        self.assertEqual("unverified", health.attach(self.rows, previous=previous, now=100)[0]["health"]["state"])

    def test_explicit_disabled_and_reenabled(self):
        self.rows[0]["enabled"] = False
        disabled = health.attach(self.rows, now=100)
        self.assertEqual("disabled", disabled[0]["health"]["state"])
        self.rows[0]["enabled"] = True
        self.assertEqual("unverified", health.attach(self.rows, previous={"items": disabled}, now=101)[0]["health"]["state"])

    def test_adapter_change_resets_failures(self):
        first = self.round(100)
        next_row = self.round(200, previous={"items": first}, adapter="new")[0]
        self.assertEqual(1, next_row["health"]["consecutiveFailures"])

    def test_region_change_resets_failures(self):
        first = self.round(100)
        report = self.sample(200)
        report["platforms"][0]["region"] = "other-region"
        next_row = health.attach(self.rows, report, {"items": first}, now=200)[0]
        self.assertEqual(1, next_row["health"]["consecutiveFailures"])

    def test_missing_sample_runtime_and_region_remain_unknown(self):
        for result in ("sample_required", "runtime_limited", "region_required", "login_required"):
            row = self.round(100, result)[0]
            self.assertEqual("unverified", row["health"]["state"])
            self.assertTrue(row["enabled"])

    def test_partial_and_finite_pagination(self):
        report = self.sample(100, "ok")
        report["platforms"][0]["capabilities"]["pagination"] = "not_applicable"
        self.assertEqual("available", health.attach(self.rows, report, now=100)[0]["health"]["state"])
        report["platforms"][0]["capabilities"]["media"] = "fail"
        self.assertEqual("partial", health.attach(self.rows, report, now=100)[0]["health"]["state"])
        prior = None
        for at in (100, 200, 300):
            report["platforms"][0]["checkedAt"] = at
            prior = {"items": health.attach(self.rows, report, prior, now=at)}
        self.assertEqual("partial", prior["items"][0]["health"]["state"])

    def test_reject_future_duplicate_and_secret_metadata(self):
        for mutation in ("future", "duplicate", "secret"):
            report = self.sample(100)
            if mutation == "future":
                report["platforms"][0]["checkedAt"] = 10000
            elif mutation == "duplicate":
                report["platforms"].append(copy.deepcopy(report["platforms"][0]))
            else:
                report["platforms"][0]["reason"] = "cookie=secret"
            with self.assertRaises(ValueError):
                health.attach(self.rows, report, now=100)
