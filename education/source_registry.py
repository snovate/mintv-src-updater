"""Evidence-backed source inventory, independent of playable course publication."""
import argparse
import copy
import datetime as dt
import json
from pathlib import Path
import re
import urllib.parse

ROOT = Path(__file__).parent


def public_url(value):
    if not isinstance(value, str):
        raise ValueError("Source URL must be text")
    parsed = urllib.parse.urlsplit(value)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username
            or parsed.password or parsed.fragment):
        raise ValueError("Source evidence requires credential-free HTTPS")
    # Inventory URLs are public entrances, never signed resource addresses.
    if any(re.search(r"token|auth|secret|password|signature|cookie", key, re.I)
           for key, _ in urllib.parse.parse_qsl(parsed.query)):
        raise ValueError("Source URL contains authentication parameters")
    return value


def load(path=ROOT / "source-registry.json", framework=ROOT / "framework.json"):
    registry = json.loads(Path(path).read_text(encoding="utf-8"))
    roots = {row["code"]: row["name"] for row in
             json.loads(Path(framework).read_text(encoding="utf-8"))["regions"]
             if not row["parent"]}
    evidence = registry["evidence"]
    public_url(evidence["portal"])
    public_url(evidence["navigation"])
    dt.date.fromisoformat(evidence["observedOn"])
    regions = registry["regions"]
    codes = [row["code"] for row in regions]
    if len(set(codes)) != len(codes) or set(codes) != set(roots):
        raise ValueError("Source inventory must account for every framework province exactly once")
    sources = list(registry["sources"])
    for row in regions:
        if row["name"] != roots[row["code"]]:
            raise ValueError("Region name differs from framework")
        if row.get("portalName"):
            sources.append(directory("province-" + row["code"], row["name"],
                                     row["portalName"], row["code"], evidence))
        elif not row.get("reason"):
            raise ValueError("Unqualified region needs an explicit reason")
    for row in registry.get("additionalDirectories", []):
        sources.append(directory(row["id"], row["name"], row["portalName"],
                                 row["region"], evidence))
    identities = set()
    for source in sources:
        ident = source["id"]
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", ident) or ident in identities:
            raise ValueError("Invalid or duplicate source id")
        identities.add(ident)
        if source["region"] not in roots and source["region"] != "national":
            raise ValueError("Unknown source region")
        if source["kind"] not in ("directory", "course-catalog", "resource-catalog",
                                  "textbook", "archive"):
            raise ValueError("Unknown source kind")
        if source["access"] not in ("public", "mixed", "unknown", "login-required"):
            raise ValueError("Unknown source access policy")
        if source["status"] not in ("integrated", "discovery-only", "disabled"):
            raise ValueError("Unknown source status")
        if source["adapter"] not in ("publicDiscovery", "smartedu", "cctvEducation",
                                     "wuhanEducation"):
            raise ValueError("Unknown education adapter")
        public_url(source["url"])
        public_url(source["evidenceUrl"])
        if not source.get("note"):
            raise ValueError("Source qualification note missing")
        if not isinstance(source.get("discovery"), bool):
            raise ValueError("Explicit discovery policy required")
        if source["discovery"] and (source["access"] == "login-required"
                                    or source["status"] == "disabled"):
            raise ValueError("Restricted/disabled source cannot be discovered")
        for host in source.get("allowedHosts", []):
            if not isinstance(host, str) or not re.fullmatch(r"[a-z0-9.-]+", host):
                raise ValueError("Invalid discovery host")
        discovery_config(source)
    return {**registry, "sources": sources}


def discovery_config(source):
    """Preserve explicit collector settings; never infer mappings from a portal."""
    config = source.get("collector", {})
    if not isinstance(config, dict):
        raise ValueError("Source collector configuration must be an object")
    allowed = {"jsonCatalogs", "embeddedJson", "sitemaps", "maxPages", "maxDepth",
               "followPattern", "encoding", "course", "lessonTitlePattern", "mode"}
    if set(config) - allowed:
        raise ValueError("Unknown source collector setting")
    for key in ("jsonCatalogs", "embeddedJson", "sitemaps"):
        if key in config and not isinstance(config[key], list):
            raise ValueError("Source collector lists must be arrays")
    for mapping in config.get("jsonCatalogs", []):
        if not isinstance(mapping, dict):
            raise ValueError("Source JSON mapping must be an object")
        public_url(mapping.get("url"))
    for url in config.get("sitemaps", []):
        public_url(url)
    if config.get("mode", "discover") not in ("discover", "collect"):
        raise ValueError("Invalid source collector mode")
    return copy.deepcopy(config)


def directory(ident, name, portal_name, region, evidence):
    return {"id": ident, "name": name + "官方地方平台入口",
            "region": region, "kind": "directory",
            "url": evidence["portal"].rstrip("/") + "/home/province?" +
                   urllib.parse.urlencode({"name": portal_name}),
            "evidenceUrl": evidence["navigation"], "access": "unknown",
            "adapter": "publicDiscovery", "status": "discovery-only",
            "discovery": True,
            "note": "Official navigation route; dynamic directory, not a qualified course catalog."}


def report(registry):
    sources = registry["sources"]
    return {"evidence": registry["evidence"],
            "regionCount": len(registry["regions"]),
            "sourceCount": len(sources),
            "regions": [{**row, "sourceIds": [
                s["id"] for s in sources if s["region"] == row["code"]]}
                for row in registry["regions"]],
            "sources": sources,
            "policy": "Inventory completeness is not curriculum, textbook or playable-media coverage."}


def prepare(options, previous=None, registry=None):
    """Rotate a bounded subset without changing dedicated structured collectors."""
    registry = registry or load()
    inventory = report(registry)
    previous = previous or {}
    raw_offset = previous.get("nextOffset", 0)
    offset = raw_offset if isinstance(raw_offset, int) and raw_offset >= 0 else 0
    budget = max(0, min(int(options.get("maxSourcesPerRun", 2)), 8))
    available = [s for s in registry["sources"] if s["discovery"]]
    selected = [available[(offset + i) % len(available)]
                for i in range(min(budget, len(available)))] if available else []
    inventory["selectedSourceIds"] = [s["id"] for s in selected]
    inventory["nextOffset"] = (offset + len(selected)) % max(1, len(available))
    return [{"id": "registry-" + s["id"], "name": s["name"],
             "seeds": [s["url"]], "allowedHosts": s.get("allowedHosts", []),
             "mode": "discover", "maxPages": 1, "maxDepth": 0,
             **discovery_config(s)}
            for s in selected], inventory


def audit(registry, fetch):
    """Check public entrances only. HTTP success never implies playable coverage."""
    result = report(registry)
    result["checkedAt"] = dt.datetime.now(dt.timezone.utc).isoformat()
    checks = []
    for source in registry["sources"]:
        row = {"id": source["id"], "state": "not-checked"}
        if source["access"] == "login-required" or source["status"] == "disabled":
            row["state"] = "skipped-by-policy"
        else:
            try:
                body, final, elapsed = fetch(source["url"])
                host = urllib.parse.urlsplit(final).hostname
                allowed = {urllib.parse.urlsplit(source["url"]).hostname,
                           *source.get("allowedHosts", [])}
                row.update(state="reachable" if body and host in allowed
                           else "redirect-review" if host not in allowed else "empty",
                           responseMs=elapsed, finalHost=host, bytes=len(body))
            except Exception as error:
                row.update(state="failed", error=type(error).__name__,
                           httpStatus=getattr(error, "code", None))
        checks.append(row)
    result["checks"] = checks
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", type=Path, default=ROOT / "source-registry.json")
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--audit", action="store_true")
    args = parser.parse_args()
    registry = load(args.registry)
    from update import atomic, fetch
    result = audit(registry, fetch) if args.audit else report(registry)
    atomic(args.report, result)
    print(json.dumps({"regions": result["regionCount"], "sources": result["sourceCount"],
                      "report": str(args.report)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
