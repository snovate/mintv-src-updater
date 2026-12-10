"""Bounded CMS category-content checks; no playback or other catalog changes."""
import datetime as dt
import json
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from content_policy import classify

GENRES = set("动作 喜剧 爱情 科幻 恐怖 剧情 战争 犯罪 悬疑 惊悚 灾难 冒险 奇幻 武侠 历史 古装 仙侠 玄幻 都市 家庭 青春 偶像 军旅 谍战 刑侦 农村 职场 自然 动物 人文 科技 社会 旅行 美食".split())
ALIASES = {"军事": "军旅", "谍报": "谍战", "侦探": "刑侦", "乡村": "农村",
           "科学": "科技", "旅游": "旅行", "古装仙侠": "古装,仙侠",
           "武侠仙侠": "武侠,仙侠", "自然地理": "自然", "野生动物": "动物"}


def genres(value):
    result = []
    for part in re.split(r"[,，/|、;\s]+", str(value or "")):
        part = re.sub(r"(?:题材|电视剧|纪录片|记录片|电影|片|剧)$", "", part)
        for label in ALIASES.get(part, part).split(","):
            if label in GENRES and label not in result:
                result.append(label)
    return result


def media_kind(name):
    name = str(name or "").lower()
    if "短剧" in name or name in {
            "古装仙侠", "现代都市", "反转爽剧", "脑洞悬疑", "年代穿越", "重生民国",
            "女频恋爱", "言情总裁", "成长逆袭", "穿越年代", "反转爽文"}:
        return "short"
    if any(x in name for x in ("纪录", "记录", "documentary")):
        return "documentary"
    if any(x in name for x in ("动漫电影", "动画电影")) or name in ("动画片", "动漫片"):
        return "movie"
    if any(x in name for x in ("动漫", "动画", "番剧", "anime")):
        return "anime"
    if any(x in name for x in ("综艺", "真人秀", "晚会", "variety")):
        return "variety"
    if name.endswith("剧") or name in ("series", "tv", "剧集"):
        return "series"
    if any(x in name for x in ("电影", "片", "movie", "film")):
        return "movie"
    return ""


def normalize(native):
    """Resolve genuine parent evidence once on the server, never on page entry."""
    by_id = {row["type_id"]: row for row in native}
    for row in native:
        row.pop("xmintvMediaKind", None)
        cursor, visited, kind = row, set(), ""
        while cursor and cursor["type_id"] not in visited:
            visited.add(cursor["type_id"])
            kind = media_kind(cursor["type_name"])
            if kind:
                break
            cursor = by_id.get(cursor.get("type_pid"))
        if kind:
            row["xmintvMediaKind"] = kind
        cursor, visited, restricted = row, set(), False
        while cursor and cursor["type_id"] not in visited:
            visited.add(cursor["type_id"])
            text = cursor.get("type_name", "")
            restricted |= classify(cursor, text, "noadult") == "adult" or bool(
                re.search(r"理论片|擦边|写真热舞|两性课堂|福利", text))
            cursor = by_id.get(cursor.get("type_pid"))
        row["contentRating"] = "adult" if restricted else "noadult"
        labels = genres(row["type_name"])
        if labels:
            row["xmintvGenres"] = labels
    return native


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
                parent_id = next((row[k] for k in ("type_pid", "parent_id", "pid")
                                  if row.get(k) is not None), None)
                if parent_id is not None:
                    route["type_pid"] = str(parent_id)
                filters = value.get("filters", {})
                if isinstance(filters, dict) and isinstance(filters.get(str(key)), list):
                    route["filters"] = filters[str(key)]
                result.append(route)
        return normalize(result[:200])
    except (ValueError, AttributeError, TypeError):
        try:
            root = ET.fromstring(body)
        except ET.ParseError:
            return []
        return normalize([{"type_id": r.attrib["id"], "type_name": (r.text or "").strip(),
                           **({"type_pid": r.attrib.get("pid", r.attrib.get("parentid"))}
                              if r.attrib.get("pid", r.attrib.get("parentid")) else {})}
                for parent in root.iter() if parent.tag.rsplit("}", 1)[-1] == "class"
                for r in parent if r.attrib.get("id") and (r.text or "").strip()][:200])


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
        result = []
        for r in root.iter():
            if r.tag.rsplit("}", 1)[-1] != "video":
                continue
            values = {child.tag.rsplit("}", 1)[-1]: "".join(child.itertext()).strip()
                      for child in r}
            if not values.get("id") or not values.get("name"):
                continue
            result.append({"vod_id": values["id"], "vod_name": values["name"],
                           "type_id": values.get("tid", ""),
                           "type_name": values.get("type", ""),
                           "vod_class": values.get("class", values.get("vod_class", "")),
                           "contentRating": values.get("contentRating", "")})
        return result


def target(api, route, page=1):
    parts = urllib.parse.urlsplit(api)
    query = dict(urllib.parse.parse_qsl(parts.query, keep_blank_values=True))
    query.update(ac="detail", pg=str(page), t=str(route))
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
    # Fixed routes are derived from the native parent tree. Keep every route ID
    # and its ancestors together when trimming optional category metadata.
    import vod_wire
    required_by_site = []
    for site in sites:
        categories = site.get("xmintvCategories", [])
        by_id = {str(row.get("type_id", "")).strip(): row
                 for row in categories if isinstance(row, dict)
                 and str(row.get("type_id", "")).strip()}
        required = set()
        for route in vod_wire.build_routes(site):
            current = str(route.get("id", "")).strip()
            visited = set()
            while current and current not in visited and current in by_id:
                visited.add(current)
                required.add(current)
                current = str(by_id[current].get("type_pid", "")).strip()
        required_by_site.append(required)
    size = len(json.dumps({"sites": sites}, ensure_ascii=False, indent=2).encode())
    if size <= budget:
        return
    base = [{k: v for k, v in site.items() if k != "xmintvCategories"} for site in sites]
    remaining = budget - len(json.dumps({"sites": base}, ensure_ascii=False, indent=2).encode())
    quota = max(0, remaining // max(1, len(sites)) - 128)
    for site, required_ids in zip(sites, required_by_site):
        good = {row.get("id") for row in site.get("xmintvCategoryChecks", [])
                if row.get("state") == "content"}
        native = site.get("xmintvCategories", [])
        ordered = sorted(native, key=lambda row: (
            0 if row.get("xmintvLocalGenre") or row.get("xmintvGenres")
            else 1 if row.get("type_id") in good else 2))
        selected, used = [], 0
        required = [row for row in native
                    if str(row.get("type_id", "")).strip() in required_ids]
        for row in required:
            cost = len(json.dumps(row, ensure_ascii=False, indent=2).encode()) + 80
            selected.append(row)
            used += cost
        for row in ordered:
            if str(row.get("type_id", "")).strip() in required_ids:
                continue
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
    started = time.monotonic()
    # Sample across the directory, including later documentary/news entries.
    # Prioritize rare explicit categories; rotate the rest across updates.
    rare = {"仙侠", "玄幻", "军旅", "谍战", "刑侦", "农村",
            "自然", "动物", "人文", "科技", "社会", "旅行", "美食"}
    offset = int(site.get("xmintvCategoryCursor", 0)) % len(native)
    rotated = [(i + offset) % len(native) for i in range(len(native))]
    indices = sorted(rotated, key=lambda i: (
        0 if rare.intersection(native[i].get("xmintvGenres", []))
             and not previous.get(native[i]["type_id"], {}).get("lastGoodAt") else 1,
        0 if native[i].get("xmintvMediaKind") == "documentary"
             and not previous.get(native[i]["type_id"], {}).get("lastGoodAt") else 1))
    indices = indices[:limit]
    for index in indices:
        remaining = budget - (time.monotonic() - started)
        if remaining < 0.25:
            break
        route = native[index]
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        observation = {"id": route["type_id"], "name": route["type_name"], "checkedAt": now}
        try:
            # Broader routes rotate through three pages over successive rounds.
            # Native fine categories always start at their first page.
            page = (int(site.get("xmintvCategoryRound", 0)) % 3 + 1
                    if route.get("xmintvMediaKind") in ("series", "documentary")
                    and not route.get("xmintvGenres") else 1)
            data, elapsed = fetch(target(site["api"], route["type_id"], page), 256 * 1024,
                                  timeout=min(timeout, remaining))
            content = matching_rows(rows(data), route, native)
            if site.get("contentRating") != "adult":
                content = [item for item in content if classify(item,
                    str(item.get("type_name", "")) + " " + str(item.get("vod_class", "")),
                    "noadult") == "noadult"]
            count = len(content)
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
    # Publish only the source's actual category tree. A genre found on a
    # sampled work is useful for diagnostics, but it has no native category ID
    # and therefore cannot become a client route.
    site["xmintvCategories"] = native
    site["xmintvCategoryCursor"] = (offset + len(checked)) % len(native)
    site["xmintvCategoryRound"] = int(site.get("xmintvCategoryRound", 0)) + 1
    site["xmintvCategoryChecks"] = [value for key, value in previous.items() if key in ids]
    usable = sum(row["state"] == "content" for row in checked)
    site["xmintvCategoryContentCount"] = usable
    site["xmintvCategoryState"] = ("content-verified" if usable else
                                   "metadata-only" if native else "missing")
    return site["xmintvCategoryState"]
