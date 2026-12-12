"""Refresh only the canonical live platform manifest; no VOD or IPTV side effects."""
import datetime as dt
import json
import live_platforms
import update_sources
import live_health
import argparse
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", type=Path)
    parser.add_argument("--prepare", type=Path, help="Prepare adapter inputs without network homepage probes or publication")
    args = parser.parse_args()
    config = json.loads(update_sources.CONFIG.read_text(encoding="utf-8"))
    if args.prepare:
        expanded, _ = live_platforms.prepare_discoveries(config)
        rows = live_platforms.normalize(expanded)
        args.prepare.parent.mkdir(parents=True, exist_ok=True)
        args.prepare.write_text(json.dumps({"items": rows}), encoding="utf-8")
        return
    try:
        previous = json.loads((update_sources.OUTPUT / "platforms.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        previous = None
    if args.report:
        import export_live_probe
        import hashlib
        sources = export_live_probe.verify()
        report = json.loads(args.report.read_text(encoding="utf-8"))
        expanded, _ = live_platforms.prepare_discoveries(config)
        rows = live_platforms.normalize(expanded)
        old_rows = {row["id"]: row for row in (previous or {}).get("items", [])}
        for row in rows:
            old = old_rows.get(row["id"], {})
            row["probe"] = old.get("probe", "disabled")
            row["checkedAt"] = old.get("checkedAt", 0)
        if {row["id"] for row in rows} != {row["id"] for row in report["platforms"]}:
            raise ValueError("INCOMPLETE_PLATFORM_HEALTH_COVERAGE")
        if report.get("adapterVersion") != sources["adapterVersion"]:
            raise ValueError("PROBE_ADAPTER_MISMATCH")
        if any(sample.get("adapterVersion") != sources["adapterVersion"]
               or sample.get("detectorVersion") != report.get("detectorVersion") for sample in report["platforms"]):
            raise ValueError("INCONSISTENT_PROBE_VERSION")
        runner = Path(__file__).parent / "live-probe/src/main/java/com/fongmi/android/tv/model/broadcast/LiveHealthProbe.java"
        # Tie evidence to the actual detector source as well as the adapter export.
        report_hash = report.get("detectorSha256")
        if report_hash != hashlib.sha256(runner.read_bytes()).hexdigest():
            raise ValueError("PROBE_DETECTOR_MISMATCH")
        rows = live_health.attach(rows, report, previous)
        stats = {"total": len(rows), "healthStates": {
            state: sum(row["health"]["state"] == state for row in rows) for state in sorted(live_health.STATES)}}
    else:
        rows, stats = update_sources.collect_platforms(config)
    manifest = {"generatedAt": int(dt.datetime.now(dt.timezone.utc).timestamp()),
                "items": rows, "stats": stats}
    live_platforms.validate_manifest(manifest)
    update_sources.publish("platforms.json", manifest)
    print(json.dumps({"platforms": len(rows), "enabled": sum(row["enabled"] for row in rows),
                      "stats": stats}))


if __name__ == "__main__":
    main()
