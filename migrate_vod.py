"""Rebuild VOD category memberships without probing media or touching TV/live."""
import argparse
import json
import os
import subprocess
from pathlib import Path
import vod_wire


def atomic_json(path, document):
    data = json.dumps(document, ensure_ascii=False, separators=(",", ":"))
    if not data:
        raise ValueError("empty snapshot")
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(data, encoding="utf-8")
    os.replace(temporary, path)


def migrate(path):
    old = json.loads(path.read_text(encoding="utf-8-sig"))
    value = vod_wire.compact(vod_wire.expand(old), int(old.get("mode", 0)))
    vod_wire.validate(value)
    atomic_json(path, value)
    return value


def client_assets(root, snapshot):
    # Retain every local/manual/adult site. Use server metadata for matching
    # identities, not a replacement of the client's complete source set.
    by_key = {s["key"]: s for s in snapshot["sites"]}
    by_api = {s.get("api"): s for s in snapshot["sites"]}
    for name in ("vod-yes.json", "vod-not.json"):
        path = root / name
        wrapper = json.loads(path.read_text(encoding="utf-8-sig"))
        raw = vod_wire.expand(wrapper["payload"])
        for site in raw["sites"]:
            supplied = by_key.get(site["key"]) or by_api.get(site.get("api"))
            if supplied:
                metadata = vod_wire.expand({"ver": 2, "sites": [supplied]})["sites"][0]
                site["xmintvCategories"] = metadata["xmintvCategories"]
            site["xmintvCategories"] = vod_wire.prepare_categories(
                site.get("xmintvCategories", []))
            site.pop("xmintvFixedRoutes", None)
        vod_wire.validate(vod_wire.compact(raw, int(raw.get("mode", 0))))
        # Local envelopes keep the existing internal CatalogFormat schema;
        # transport keys are decoded once, not reinterpreted on every read.
        wrapper["payload"] = raw
        wrapper["payload"]["lives"] = raw.get("lives", [])
        wrapper["payload"]["parses"] = raw.get("parses", [])
        wrapper["payload"]["ratingSchema"] = 2
        atomic_json(path, wrapper)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--snapshot", type=Path, default=Path("output/vod.json"))
    parser.add_argument("--client-assets", type=Path)
    parser.add_argument("--github", help="Read the current base snapshot from this repository")
    parser.add_argument("--gh", default="gh")
    args = parser.parse_args()
    if args.github:
        latest = subprocess.check_output([
            args.gh, "api", f"repos/{args.github}/contents/output/vod.json",
            "-H", "Accept: application/vnd.github.raw+json"], encoding="utf-8")
        base = json.loads(latest)
        vod_wire.validate(vod_wire.compact(vod_wire.expand(base)))
        atomic_json(args.snapshot, base)
    snapshot = migrate(args.snapshot)
    if args.client_assets:
        client_assets(args.client_assets, snapshot)
    print(f"Migrated {len(snapshot['sites'])} sources; no network probes performed.")
