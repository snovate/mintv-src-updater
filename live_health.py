"""Live-only health transitions. Unknown is never a fabricated successful probe."""
from __future__ import annotations
import copy
import time
import re

CHECKS = ("categories", "rooms", "pagination", "playResolve", "media")
RESULTS = frozenset(("ok", "fail", "empty", "not_applicable", "not_run", "sample_required",
                     "runtime_limited", "region_required", "login_required"))
STATES = frozenset(("available", "partial", "temporarily_unavailable", "unverified", "disabled"))
TTL = 8 * 3600


def validate(value):
    if not isinstance(value, dict) or value.get("state") not in STATES:
        raise ValueError("INVALID_LIVE_HEALTH")
    if set(value.get("capabilities", {})) != set(CHECKS):
        raise ValueError("INVALID_LIVE_CHECKS")
    if any(result not in RESULTS for result in value["capabilities"].values()):
        raise ValueError("INVALID_LIVE_RESULT")
    for field in ("checkedAt", "expiresAt", "consecutiveFailures", "consecutiveSuccesses"):
        if type(value.get(field)) is not int or value[field] < 0:
            raise ValueError("INVALID_LIVE_TIME_OR_STREAK")
    if value["expiresAt"] < value["checkedAt"] or value["expiresAt"] - value["checkedAt"] > TTL:
        raise ValueError("INVALID_LIVE_EXPIRY")
    for field in ("region", "adapterVersion", "detectorVersion", "reason"):
        if not isinstance(value.get(field), str) or not re.fullmatch(r"[a-zA-Z0-9_-]{0,160}", value[field]):
            raise ValueError("INVALID_LIVE_METADATA")


def attach(rows, report=None, previous=None, now=None):
    now = int(time.time()) if now is None else now
    previous = {row["id"]: row for row in (previous or {}).get("items", [])}
    samples = {}
    if report:
        if not isinstance(report.get("platforms"), list):
            raise ValueError("INVALID_LIVE_REPORT")
        for sample in report["platforms"]:
            if sample["id"] in samples:
                raise ValueError("DUPLICATE_LIVE_PROBE")
            samples[sample["id"]] = sample
    output = copy.deepcopy(rows)
    for row in output:
        old = previous.get(row["id"], {}).get("health", {})
        sample = samples.get(row["id"])
        health = dict(state="unverified", checkedAt=0, expiresAt=0,
                      capabilities={key: "not_run" for key in CHECKS},
                      consecutiveFailures=0, consecutiveSuccesses=0,
                      region="", adapterVersion="", detectorVersion="", reason="NO_FRESH_PROBE")
        if old:
            try:
                validate(old)
                health = copy.deepcopy(old)
            except ValueError:
                pass
        if sample:
            checked = sample.get("checkedAt", 0)
            caps = sample.get("capabilities", {})
            if (type(checked) is not int or checked > now + 300 or checked < 0
                    or set(caps) != set(CHECKS) or any(value not in RESULTS for value in caps.values())):
                raise ValueError("INVALID_LIVE_SAMPLE")
            # Re-publishing one report is not a second failure/success round.
            if checked > health["checkedAt"]:
                same_adapter = health["adapterVersion"] == sample.get("adapterVersion", "")
                recent = (health["expiresAt"] >= checked and same_adapter
                          and health["region"] == sample.get("region", ""))
                failed = (caps["rooms"] in ("fail", "empty") or caps["playResolve"] == "fail"
                          or caps["media"] == "fail")
                complete = caps["media"] == "ok" and all(
                    value in ("ok", "not_applicable") for value in caps.values())
                failures = (health["consecutiveFailures"] if recent else 0) + 1 if failed else 0
                successes = (health["consecutiveSuccesses"] if recent else 0) + 1 if complete else 0
                state = ("available" if complete else "temporarily_unavailable" if failures >= 3
                         and caps["rooms"] != "ok" and caps["media"] != "ok"
                         else "partial" if any(value == "ok" for value in caps.values()) else "unverified")
                health = dict(state=state, checkedAt=checked, expiresAt=checked + TTL,
                              capabilities=dict(caps), consecutiveFailures=failures,
                              consecutiveSuccesses=successes,
                              region=sample.get("region", ""), adapterVersion=sample.get("adapterVersion", ""),
                              detectorVersion=sample.get("detectorVersion", ""), reason=sample.get("reason", ""))
        if not row["enabled"]:
            health["state"] = "disabled"
            health["reason"] = "CONFIG_DISABLED"
        elif health["state"] == "disabled" or health["expiresAt"] <= now:
            health["state"] = "unverified"
            health["reason"] = "PROBE_EXPIRED" if health["checkedAt"] else "NO_FRESH_PROBE"
        validate(health)
        row["health"] = health
    return output
