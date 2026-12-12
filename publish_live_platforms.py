"""Refresh only the canonical live platform manifest; no VOD or IPTV side effects."""
import datetime as dt
import json
import live_platforms
import update_sources


def main():
    config = json.loads(update_sources.CONFIG.read_text(encoding="utf-8"))
    rows, stats = update_sources.collect_platforms(config)
    manifest = {"generatedAt": int(dt.datetime.now(dt.timezone.utc).timestamp()),
                "items": rows, "stats": stats}
    live_platforms.validate_manifest(manifest)
    update_sources.publish("platforms.json", manifest)
    print(json.dumps({"platforms": len(rows), "enabled": sum(row["enabled"] for row in rows),
                      "stats": stats}))


if __name__ == "__main__":
    main()
