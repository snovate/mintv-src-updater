"""Canonical live platform manifest and declarative-rule validation, independent of VOD/IPTV."""
from __future__ import annotations

import copy
import hashlib
import json
import re
import urllib.parse

NATIVE_IDS = frozenset((
    "huya", "douyu", "bilibili", "douyin", "showroom", "chzzk", "inke", "missevan",
    "acfun", "picarto", "cc", "twitcasting", "steambroadcast", "kuaishou", "seventeenlive",
    "jdlive", "kilakila", "sixroom", "yy", "weibo", "xiaohongshu", "kugoulive", "baidulive",
    "looklive", "twitch", "soop", "youtube", "tiktok", "kick", "bigo", "liveme", "niconico",
    "fc2live", "pandalive",
))
ROOM_ONLY = frozenset(("xiaohongshu", "youtube", "tiktok"))
RETIRED = frozenset(("kick",))
PATH = re.compile(r"(?:\$|[a-zA-Z0-9_@-]+(?:\.[a-zA-Z0-9_@-]+)*)\Z")
VARIABLE = re.compile(r"\$\{([a-zA-Z][a-zA-Z0-9_]*)}")


def canonical_url(value):
    parsed = urllib.parse.urlsplit(str(value).strip())
    if not public_entry(value):
        raise ValueError("INVALID_PLATFORM_ENTRY")
    host = parsed.hostname.lower()
    port = parsed.port
    authority = host + (f":{port}" if port and port not in (80, 443) else "")
    return urllib.parse.urlunsplit((parsed.scheme.lower(), authority, parsed.path or "/", parsed.query, ""))


def address_kind(value):
    """Conservative URL classification; unknown API paths are never guessed as room IDs."""
    parsed = urllib.parse.urlsplit(value)
    path = parsed.path.lower().rstrip("/")
    if path.endswith((".m3u", ".m3u8")):
        return "media" if path.endswith(".m3u8") else "playlist"
    if path.endswith((".flv", ".mpd", ".mp4", ".ts")):
        return "media"
    if not path:
        return "homepage"
    if any(part in path.split("/") for part in ("category", "categories", "directory", "g", "p", "area")):
        return "category"
    if any(part in path.split("/") for part in ("room", "watch", "livestream", "channel")) or re.fullmatch(r"/[0-9]+", path):
        return "room"
    return "entry"


def prepare_discoveries(config):
    """Match only exact, configured hosts. Unknown sites are retained as disabled candidates."""
    expanded = copy.deepcopy(config)
    known = {}
    for item in config.get("platforms", []):
        for entry in [item.get("entryUrl", item.get("url", "")), *item.get("entries", [])]:
            if public_entry(entry):
                known.setdefault(urllib.parse.urlsplit(entry).hostname.lower(), item)
    templates = {}
    for template in config.get("platformRules", []):
        validate_rule(template["rule"])
        for host in template["matchHosts"]:
            if not isinstance(host, str) or host != host.lower() or not re.fullmatch(r"[a-z0-9][a-z0-9.-]*", host):
                raise ValueError("INVALID_MATCH_HOST")
            if host in templates:
                raise ValueError("AMBIGUOUS_RULE_MATCH")
            templates[host] = template
    discoveries = []
    excluded = []
    for supplied in config.get("platformDiscoveries", []):
        item = {"url": supplied} if isinstance(supplied, str) else copy.deepcopy(supplied)
        entry = canonical_url(item.get("entryUrl", item.get("url", "")))
        host = urllib.parse.urlsplit(entry).hostname
        kind = address_kind(entry)
        if kind in ("playlist", "media"):
            excluded.append({"url": entry, "kind": kind})
            continue
        matched = known.get(host)
        template = templates.get(host)
        if matched and "id" not in item:
            item.update({key: copy.deepcopy(matched[key]) for key in ("id", "name", "connector") if key in matched})
        if template and "connector" not in item and (not matched or matched.get("connector", {}).get("type") == "pending"):
            item.setdefault("id", template["id"])
            item.setdefault("name", template["name"])
            item["connector"] = {"type": "rules", "rule": copy.deepcopy(template["rule"])}
        item.setdefault("id", "discovered_" + hashlib.sha256(host.encode()).hexdigest()[:16])
        item.setdefault("name", host)
        item["entryUrl"] = entry
        discoveries.append(item)
    expanded["platformDiscoveries"] = discoveries
    return expanded, excluded


def path_value(root, path):
    if path == "$":
        return root
    value = root
    for part in path.split("."):
        if isinstance(value, dict):
            value = value.get(part)
        elif isinstance(value, list) and part.isdecimal() and int(part) < len(value):
            value = value[int(part)]
        else:
            return None
    return value


def scalar(value):
    if value is None or isinstance(value, (dict, list)):
        return ""
    if isinstance(value, bool):
        return str(value).lower()
    return str(value)


def substitute(text, variables, encode=False):
    def replace(match):
        if match[1] not in variables:
            raise ValueError("MISSING_RULE_VARIABLE")
        value = str(variables[match[1]])
        return urllib.parse.quote(value, safe="") if encode else value
    return VARIABLE.sub(replace, text)


def substitute_json(value, variables):
    if isinstance(value, str):
        return substitute(value, variables)
    if isinstance(value, dict):
        return {key: substitute_json(item, variables) for key, item in value.items()}
    if isinstance(value, list):
        return [substitute_json(item, variables) for item in value]
    return value


def mapped_field(row, mapping):
    if isinstance(mapping, str):
        return scalar(path_value(row, mapping))
    paths = mapping.get("paths", [mapping.get("path", "@absent")])
    value = next((scalar(path_value(row, path)) for path in paths
                  if scalar(path_value(row, path)).strip()), str(mapping.get("default", "")))
    value = str(mapping.get("values", {}).get(value, value))
    transform = mapping.get("transform", "text")
    if transform == "lower":
        value = value.lower()
    elif transform == "boolean":
        value = str(value.lower() in ("1", "true")).lower()
    elif transform == "seconds":
        value = str(int(value) * 1000)
    return value


def inspect_directory(rule, request, sample_room=""):
    """Probe declared directory operations, with the same paths/checks as the client."""
    variables = {"category": "", "page": "1", "offset": "0", "cursor": ""}
    counts = {}
    for operation in ("categories", "rooms", "play"):
        if operation not in rule:
            continue
        if operation == "play":
            if not sample_room:
                raise ValueError("LIVE_PLAY_SAMPLE_REQUIRED")
            variables["room"] = sample_room
        spec = rule[operation]
        for step in spec["steps"]:
            url = substitute(step["url"], variables, True)
            parsed = urllib.parse.urlsplit(url)
            if parsed.scheme != "https" or parsed.hostname not in rule["hosts"]:
                raise ValueError("URL_OUTSIDE_RULE_HOSTS")
            headers = {key: substitute(value, variables) for key, value in step.get("headers", {}).items()}
            body = None
            if "json" in step:
                body = json.dumps(substitute_json(step["json"], variables)).encode()
                headers["Content-Type"] = "application/json"
            elif "form" in step:
                body = urllib.parse.urlencode({key: substitute(value, variables)
                                              for key, value in step["form"].items()}).encode()
                headers["Content-Type"] = "application/x-www-form-urlencoded"
            root = request(url, step.get("method", "GET"), body, headers)
            for path, expected in step.get("checks", {}).items():
                if scalar(path_value(root, path)) != substitute(expected, variables):
                    raise ValueError("UPSTREAM_IDENTITY_OR_STATUS_MISMATCH")
            if scalar(path_value(root, spec.get("errorPath", "@absent"))).lower() in ("true", "1"):
                raise ValueError("UPSTREAM_REJECTED")
            for key, path in step.get("extract", {}).items():
                variables[key] = scalar(path_value(root, path))
        rows = path_value(root, spec["list"])
        if isinstance(rows, dict) and spec.get("singleton"):
            rows = [rows]
        if not isinstance(rows, list) or len(rows) > 5000:
            raise ValueError("DIRECTORY_SCHEMA_CHANGED")
        required = {"categories": ("id", "name"), "rooms": ("id", "title"), "play": ("url",)}[operation]
        live_rows = []
        for row in rows:
            status = mapped_field(row, spec["fields"].get("status", {"default": "unknown"}))
            if operation == "rooms" and status in ("offline", "ended"):
                continue
            for key in required:
                value = mapped_field(row, spec["fields"][key])
                if not value.strip():
                    raise ValueError("INVALID_DIRECTORY_IDENTITY")
                if operation == "play" and key == "url":
                    if not public_entry(urllib.parse.urljoin(url, value)):
                        raise ValueError("INVALID_MEDIA_URL")
            if operation == "play":
                import time
                expiry = mapped_field(row, spec["fields"].get("expiresAt", {"default": "0"}))
                if int(expiry or "0") and int(expiry) <= int(time.time() * 1000):
                    continue
            live_rows.append(row)
        if operation == "rooms" and live_rows and not sample_room:
            sample_room = mapped_field(live_rows[0], spec["fields"]["id"])
        if operation == "play" and not live_rows:
            raise ValueError("NO_PLAYABLE_STREAM")
        counts[operation] = len(live_rows)
    return counts


def field_path(value):
    if not isinstance(value, str) or not PATH.fullmatch(value):
        raise ValueError("INVALID_FIELD_PATH")


def public_entry(value):
    parsed = urllib.parse.urlsplit(value)
    return (parsed.scheme in ("https", "http") and parsed.hostname
            and not parsed.username and not parsed.password)


def validate_rule(rule):
    if not isinstance(rule, dict):
        raise ValueError("INVALID_RULE")
    if set(rule) - {"hosts", "categories", "rooms", "play"}:
        raise ValueError("UNKNOWN_RULE_OPTION")
    hosts = rule.get("hosts")
    if not isinstance(hosts, list) or not 1 <= len(hosts) <= 32:
        raise ValueError("INVALID_RULE_HOSTS")
    for host in hosts:
        if (not isinstance(host, str) or not re.fullmatch(r"[a-z0-9][a-z0-9.-]*", host)
                or host == "localhost" or host.endswith((".local", ".internal", ".lan"))
                or re.fullmatch(r"[0-9.]+", host)):
            raise ValueError("INVALID_RULE_HOST")
    if not ("rooms" in rule or "play" in rule):
        raise ValueError("EMPTY_RULE")
    for operation in ("categories", "rooms", "play"):
        if operation not in rule:
            continue
        spec = rule[operation]
        if set(spec) - {"steps", "list", "fields", "pagination", "streamHeaders", "headerFields", "errorPath", "singleton"}:
            raise ValueError("UNKNOWN_OPERATION_OPTION")
        field_path(spec["list"])
        fields = spec["fields"]
        if not isinstance(fields, dict):
            raise ValueError("INVALID_FIELDS")
        required = {"categories": {"id", "name"}, "rooms": {"id", "title"}, "play": {"url"}}[operation]
        if not required <= fields.keys():
            raise ValueError("MISSING_IDENTITY_FIELDS")
        for mapping in fields.values():
            if isinstance(mapping, str):
                field_path(mapping)
                continue
            if not isinstance(mapping, dict):
                raise ValueError("INVALID_FIELD_MAPPING")
            if set(mapping) - {"path", "paths", "default", "values", "transform"}:
                raise ValueError("UNKNOWN_FIELD_OPTION")
            if "path" in mapping:
                field_path(mapping["path"])
            for path in mapping.get("paths", []):
                field_path(path)
            if mapping.get("transform", "text") not in ("text", "url", "lower", "boolean", "seconds"):
                raise ValueError("UNKNOWN_TRANSFORM")
        steps = spec["steps"]
        if not isinstance(steps, list) or not 1 <= len(steps) <= 4:
            raise ValueError("INVALID_STEPS")
        for step in steps:
            if set(step) - {"url", "method", "headers", "form", "json", "checks", "extract"}:
                raise ValueError("UNKNOWN_STEP_OPTION")
            if any(header.lower() in ("host", "connection", "content-length") for header in step.get("headers", {})):
                raise ValueError("UNSAFE_HEADER")
            if step.get("method", "GET") not in ("GET", "POST"):
                raise ValueError("INVALID_METHOD")
            if "json" in step and "form" in step:
                raise ValueError("CONFLICTING_BODY")
            if ("json" in step or "form" in step) and step.get("method", "GET") != "POST":
                raise ValueError("BODY_REQUIRES_POST")
            parsed = urllib.parse.urlsplit(step["url"])
            if (len(step["url"]) > 8192 or parsed.scheme != "https" or parsed.hostname not in hosts
                    or parsed.username or parsed.password or "${" in parsed.netloc):
                raise ValueError("URL_OUTSIDE_RULE_HOSTS")
            for key, path in step.get("extract", {}).items():
                if (not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]*", key)
                        or key in ("category", "room", "page", "offset", "cursor")):
                    raise ValueError("RESERVED_VARIABLE")
                field_path(path)
            for path in step.get("checks", {}):
                field_path(path)
        paging = spec.get("pagination", {})
        if set(paging) - {"mode", "size", "next", "more"}:
            raise ValueError("UNKNOWN_PAGINATION_OPTION")
        if paging.get("mode", "none") not in ("none", "page", "offset", "cursor"):
            raise ValueError("INVALID_PAGINATION")
        if not 1 <= paging.get("size", 20) <= 500:
            raise ValueError("INVALID_PAGE_SIZE")
        for key in ("next", "more"):
            if key in paging:
                field_path(paging[key])
        if "errorPath" in spec:
            field_path(spec["errorPath"])
        for path in spec.get("headerFields", {}).values():
            field_path(path)


def normalize(config):
    """One ID per platform. Unknown entry URLs remain pending until a rule is supplied."""
    rows = {}
    for item in [*config.get("platforms", []), *config.get("platformDiscoveries", [])]:
        if not isinstance(item, dict):
            raise ValueError("INVALID_PLATFORM_RECORD")
        pid, name = str(item.get("id", "")).strip(), str(item.get("name", "")).strip()
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", pid) or not name or len(name) > 128:
            raise ValueError("INVALID_PLATFORM_ID")
        entry = canonical_url(item.get("entryUrl", item.get("url", "")))
        entries = sorted({entry, *(canonical_url(value) for value in item.get("entries", []))})
        connector = copy.deepcopy(item.get("connector", {"type": "native" if pid in NATIVE_IDS else "pending"}))
        kind = connector.get("type")
        if kind == "native":
            if pid not in NATIVE_IDS:
                raise ValueError("UNKNOWN_NATIVE_PROVIDER")
            capabilities = ([] if pid in RETIRED else ["play"] if pid in ROOM_ONLY
                            else ["categories", "rooms", "play"])
        elif kind == "rules":
            validate_rule(connector["rule"])
            capabilities = [key for key in ("categories", "rooms", "play") if key in connector["rule"]]
        elif kind == "pending":
            capabilities = []
        else:
            raise ValueError("UNKNOWN_CONNECTOR")
        row = {
            "id": pid, "name": name, "entryUrl": entry,
            "enabled": bool(item.get("enabled", True) and capabilities),
            "connector": connector, "capabilities": capabilities,
            "adult": bool(item.get("adult", False)),
            "entries": entries,
            "entryTypes": [{"url": value, "kind": address_kind(value)} for value in entries],
        }
        if item.get("sampleRoom"):
            row["sampleRoom"] = str(item["sampleRoom"])
        if pid in rows:
            previous = rows[pid]
            if previous["connector"] != connector:
                raise ValueError("CONFLICTING_PLATFORM_CONNECTOR")
            previous["entries"] = sorted(set(previous["entries"]) | set(entries))
            previous["entryTypes"] = [{"url": value, "kind": address_kind(value)} for value in previous["entries"]]
        else:
            rows[pid] = row
    if len(rows) > 500:
        raise ValueError("TOO_MANY_PLATFORMS")
    return list(rows.values())


def validate_manifest(manifest):
    if not isinstance(manifest, dict) or not isinstance(manifest.get("items"), list):
        raise ValueError("INVALID_PLATFORM_LIST")
    normalized = normalize({"platforms": manifest["items"]})
    if len(normalized) != len(manifest["items"]):
        raise ValueError("DUPLICATE_PLATFORM_ID")
    for supplied, checked in zip(manifest["items"], normalized):
        if "health" in supplied:
            import live_health
            live_health.validate(supplied["health"])
        if supplied.get("capabilities") != checked["capabilities"] or supplied.get("enabled") != checked["enabled"]:
            raise ValueError("CAPABILITY_MISMATCH")
