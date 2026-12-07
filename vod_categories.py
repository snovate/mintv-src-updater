"""Bounded CMS category-content checks; no playback or other catalog changes."""
import datetime as dt
import json
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from content_policy import classify


def categories(body):
    try:
        value = json.loads(body.decode("utf-8-sig"))
        raw = next((value.get(k) for k in ("class", "class_list", "classlist")
                    if isinstance(value.get(k), list)), [])
        result = []
        for row in raw:
            if not isinstance(row, dict):
                continue
            key = next((row[k] for k in ("type_id", "id", "typeId")
                        if row.get(k) is not None), "")
            name = next((row[k] for k in ("type_name", "name", "typeName")
                         if row.get(k)), "")
            if str(key).strip() and str(name).strip():
                route = {"type_id": str(key), "type_name": str(name)}
                # Parent evidence is retained, never inferred from numeric IDs.
                if row.get("type_pid") is not None:
                    route["type_pid"] = str(row["type_pid"])
                filters = value.get("filters", {})
                if isinstance(filters, dict) and isinstance(filters.get(str(key)), list):
                    route["filters"] = filters[str(key)]
                result.append(route)
        return result[:200]
    except (ValueError, AttributeError, TypeError):
        try:
            root = ET.fromstring(body)
        except ET.ParseError:
            return []
        return [{"type_id": r.attrib["id"], "type_name": (r.text or "").strip()}
                for parent in root.iter() if parent.tag.rsplit("}", 1)[-1] == "class"
                for r in parent if r.attrib.get("id") and (r.text or "").strip()][:200]


def rows(body):
    try:
        value = json.loads(body.decode("utf-8-sig"))
        return [row for row in value.get("list", []) if isinstance(row, dict)
                and str(row.get("vod_id", "")).strip()
                and str(row.get("vod_name", "")).strip()
                and row.get("tag") not in ("folder", "action")]
    except (ValueError, AttributeError, TypeError):
        try:
            root = ET.fromstring(body)
        except ET.ParseError:
            return []
        return [{"vod_id": r.findtext("id"), "vod_name": r.findtext("name")}
                for r in root.iter() if r.tag == "video" and r.findtext("id") and r.findtext("name")]


def target(api, route):
    parts = urllib.parse.urlsplit(api)
    query = dict(urllib.parse.parse_qsl(parts.query, keep_blank_values=True))
    query.update(ac="detail", pg="1", t=str(route))
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path,
                                  urllib.parse.urlencode(query), ""))


def matching_rows(content, route, native):
    """Reject an API ignoring t when it explicitly declares another native ID."""
    parents = {row["type_id"]: row.get("type_pid", "") for row in native}
    result = []
    for item in content:
        actual = str(item.get("type_id", "")).strip()
        if not actual:
            # Missing identity is not enough to assert a mismatch.
            result.append(item)
            continue
        visited = set()
        cursor = actual
        while cursor and cursor not in visited and cursor != route["type_id"]:
            visited.add(cursor)
            cursor = parents.get(cursor, "")
        if cursor == route["type_id"]:
            result.append(item)
    return result


def fit_metadata(sites, budget=1_700_000):
    """Keep the exported catalog below the client's existing 2 MiB transport limit.

    Trims supplementary metadata only, never sources or their original API URLs.
    """
    size = len(json.dumps({"sites": sites}, ensure_ascii=False, indent=2).encode())
    if size <= budget:
        return
    base = [{k: v for k, v in site.items() if k != "xmintvCategories"} for site in sites]
    remaining = budget - len(json.dumps({"sites": base}, ensure_ascii=False, indent=2).encode())
    quota = max(0, remaining // max(1, len(sites)) - 128)
    for site in sites:
        good = {row.get("id") for row in site.get("xmintvCategoryChecks", [])
                if row.get("state") == "content"}
        native = site.get("xmintvCategories", [])
        ordered = sorted(native, key=lambda row: (
            0 if row.get("xmintvLocalGenre") else 1 if row.get("type_id") in good else 2))
        selected, used = [], 0
        for row in ordered:
            cost = len(json.dumps(row, ensure_ascii=False, indent=2).encode()) + 80
            if used + cost > quota:
                continue
            selected.append(row)
            used += cost
        site["xmintvCategories"] = selected
        site["xmintvCategoryMetadataTruncated"] = len(selected) < len(native)


def probe(site, body, fetch, timeout=4, budget=12, limit=6):
    """Check at most six native categories within one per-source time budget.

    Unchecked/failed routes keep their identity but are never labelled verified.
    Existing good observations survive transient failures, with current state separate.
    """
    prior_categories = site.get("xmintvCategories", [])
    native = categories(body)
    if not native:
        # Metadata temporarily absent: retain the last-good native map, without
        # claiming it was verified this round.
        site["xmintvCategoryState"] = "missing"
        site["xmintvCategoryContentCount"] = 0
        return "missing"
    previous = {str(row.get("id")): row for row in site.get("xmintvCategoryChecks", [])
                if isinstance(row, dict)}
    checked = []
    native_ids = {route["type_id"] for route in native}
    genre_routes = {(row.get("type_id"), row.get("xmintvLocalGenre")): row
                    for row in prior_categories if isinstance(row, dict)
                    and row.get("xmintvLocalGenre") and row.get("type_id") in native_ids}
    started = time.monotonic()
    # Sample across the directory, including later documentary/news entries.
    indices = list(range(len(native)))
    if len(indices) > limit:
        offset = int(time.time() // 3600) % len(native)
        indices = [(round(i * (len(native) - 1) / (limit - 1)) + offset) % len(native)
                   for i in range(limit)]
    for index in indices:
        remaining = budget - (time.monotonic() - started)
        if remaining < 0.25:
            break
        route = native[index]
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        observation = {"id": route["type_id"], "name": route["type_name"], "checkedAt": now}
        try:
            data, elapsed = fetch(target(site["api"], route["type_id"]), 256 * 1024,
                                  timeout=min(timeout, remaining))
            content = matching_rows(rows(data), route, native)
            if site.get("contentRating") != "adult":
                content = [item for item in content if classify(item,
                    str(item.get("type_name", "")) + " " + str(item.get("vod_class", "")),
                    "noadult") == "noadult"]
            count = len(content)
            # Only explicit structured genre evidence, never title/synopsis guesses.
            for item in content:
                declared = str(item.get("vod_class", ""))
                for genre in re.split(r"[,，/|、;\s]+", declared):
                    if genre not in {"动作", "喜剧", "爱情", "科幻", "恐怖", "剧情", "战争",
                                     "犯罪", "悬疑", "惊悚", "灾难", "冒险", "奇幻", "武侠",
                                     "历史", "古装", "仙侠", "玄幻", "都市", "家庭", "青春",
                                     "偶像", "军旅", "谍战", "刑侦", "农村", "职场", "自然",
                                     "动物", "人文", "科技", "社会", "旅行", "美食"}:
                        continue
                    kind = str(item.get("type_name") or route["type_name"])
                    # Keep only evidence compatible with the original native route.
                    if not any(token in kind for token in ("电影", "片", "剧", "纪录", "记录")):
                        continue
                    genre_routes[(route["type_id"], genre)] = {
                        "type_id": route["type_id"], "type_name": kind,
                        "xmintvLocalGenre": genre}
            observation.update(state="content" if count else "empty", count=count, responseMs=elapsed)
            if count:
                observation["lastGoodAt"] = now
        except Exception as error:
            observation.update(state="error", count=0, error=type(error).__name__)
        old = previous.get(route["type_id"], {})
        if "lastGoodAt" not in observation and old.get("lastGoodAt"):
            observation["lastGoodAt"] = old["lastGoodAt"]
        previous[route["type_id"]] = observation
        checked.append(observation)
    ids = {route["type_id"] for route in native}
    site["xmintvCategories"] = native + list(genre_routes.values())
    site["xmintvCategoryChecks"] = [value for key, value in previous.items() if key in ids]
    usable = sum(row["state"] == "content" for row in checked)
    site["xmintvCategoryContentCount"] = usable
    site["xmintvCategoryState"] = ("content-verified" if usable else
                                   "metadata-only" if native else "missing")
    return site["xmintvCategoryState"]
