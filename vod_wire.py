"""Canonical, compact VOD snapshot wire format.

All JSON object keys emitted here are at most 12 characters. Probe diagnostics
stay in updater status; clients receive only source data and executable routes.
The updater accepts the previous compact spelling only while migrating the
last-good input; it always publishes the canonical spelling below.
"""
from __future__ import annotations

import json
import re

WIRE_VERSION = 2
MODE_GROUPED = 0
MODE_SOURCE = 1

# Display order only. Published category identities never depend on positions.
DIRECTORIES = [
    ("综合", ["全部", "电影", "电视剧", "综艺", "动漫", "纪录片", "短剧"]),
    ("电影", ["灾难", "历史", "古装", "犯罪", "奇幻", "悬疑", "动作", "喜剧",
              "爱情", "科幻", "恐怖", "剧情", "战争"]),
    ("剧集", ["国产", "香港", "台湾", "日本", "韩国", "日韩", "欧美", "泰国", "马泰", "海外", "其他地区"]),
    ("综艺", ["大陆", "港台", "日本", "韩国", "日韩", "欧美", "海外"]),
    ("动漫", ["国产", "港台", "日本", "韩国", "日韩", "欧美", "海外", "动漫电影"]),
    ("短剧", ["全部", "古装仙侠", "现代都市", "反转爽剧", "脑洞悬疑", "年代穿越",
              "重生民国", "女频恋爱", "言情总裁", "成长逆袭", "其他短剧"]),
    ("纪录片", ["全部"]),
]
GROUP_IDS = ["general", "film", "drama-region", "variety", "anime", "short", "documentary"]

ALIASES = {
    "动作片": "动作", "喜剧片": "喜剧", "爱情片": "爱情", "科幻片": "科幻",
    "恐怖片": "恐怖", "剧情片": "剧情", "战争片": "战争", "犯罪片": "犯罪",
    "悬疑片": "悬疑", "惊悚片": "惊悚", "灾难片": "灾难", "冒险片": "冒险",
    "奇幻片": "奇幻", "武侠片": "武侠", "武侠剧": "武侠",
    "历史片": "历史", "历史剧": "历史", "古装片": "古装", "古装剧": "古装",
    "军事": "军旅", "军事剧": "军旅", "谍报": "谍战", "侦探": "刑侦",
    "乡村": "农村", "古装仙侠": "古装,仙侠", "古装仙侠短剧": "古装,仙侠",
    "武侠仙侠": "武侠,仙侠", "古典武侠": "武侠", "武侠古典": "武侠",
    "现代都市": "都市", "都市剧": "都市", "都市剧集": "都市",
    "家庭篇": "家庭", "家庭剧": "家庭", "青春剧": "青春", "偶像剧": "偶像",
    "军旅剧": "军旅", "军事剧集": "军旅", "谍战剧": "谍战", "刑侦剧": "刑侦",
    "农村剧": "农村", "职场剧": "职场",
    "国产剧": "国产剧", "大陆剧": "国产剧", "内地剧": "国产剧",
    "港台剧": "香港剧", "港剧": "香港剧", "台剧": "台湾剧",
    "日韩剧": "日韩剧", "韩剧": "日韩剧", "日剧": "日韩剧",
    "欧美剧": "欧美剧", "美国剧": "欧美剧", "海外剧": "海外剧",
    "大陆综艺": "大陆综艺", "国内综艺": "大陆综艺", "港台综艺": "港台综艺",
    "日韩综艺": "日韩综艺", "欧美综艺": "欧美综艺", "海外综艺": "海外综艺",
    "国产动漫": "国产动漫", "国漫": "国产动漫", "日本动漫": "日本动漫",
    "日漫": "日本动漫", "日韩动漫": "日本动漫", "欧美动漫": "欧美动漫",
    "港台动漫": "港台动漫", "海外动漫": "海外动漫",
    "科学": "科技", "旅游": "旅行", "自然地理": "自然", "野生动物": "动物",
    "记录片": "纪录片", "纪录": "纪录片", "纪实": "纪录片",
    "动画电影": "动画电影", "动漫电影": "动漫电影",
}

SITE_KEYS = {
    "searchable": "srch", "quickSearch": "qsrc", "filterable": "fltr",
    "contentRating": "rate", "header": "head", "headers": "heads",
    "playUrl": "play", "timeout": "tout", "indexs": "idx",
    "xmintvCategories": "cats", "xmintvFixedRoutes": "routes",
}
ROUTE_KEYS = {
    "g": "group", "c": "category", "i": "id", "l": "label",
    "f": "filters", "p": "page",
}


def _norm(value: str) -> str:
    return re.sub(r"[\s\W_]+", "", str(value or "").lower(), flags=re.UNICODE)


def _kind(row: dict) -> str:
    kind = str(row.get("xmintvMediaKind", ""))
    if kind:
        return kind
    text = str(row.get("type_name", "")).lower()
    if any(word in text for word in ("纪录", "记录", "documentary")):
        return "documentary"
    if any(word in text for word in ("动漫", "动画", "番剧")):
        return "anime"
    if any(word in text for word in ("综艺", "真人秀")):
        return "variety"
    if any(word in text for word in ("电视剧", "剧", "series")):
        return "series"
    if any(word in text for word in ("电影", "片", "movie")):
        return "movie"
    return ""


def _category_slots():
    by_label: dict[str, list[tuple[int, int]]] = {}
    for group_index, (_, labels) in enumerate(DIRECTORIES):
        for category_index, label in enumerate(labels):
            by_label.setdefault(_norm(label), []).append((group_index, category_index))
    return by_label


def _matching_slots(label: str, kind: str, slots):
    # A fine-grained directory is meaningful only when its native category
    # belongs to a known media branch. Never fan an ambiguous "历史" ID out to
    # both movie history and series history.
    if not kind:
        return []
    normalized = _norm(label)
    canonical = ALIASES.get(normalized, label)
    labels = canonical.split(",")
    candidates = []
    for item in labels:
        candidates.extend(slots.get(_norm(item), []))
    if not candidates:
        candidates = slots.get(normalized, [])
    if kind == "movie":
        candidates = [item for item in candidates if item[0] in (0, 1, 5, 7)]
    elif kind == "series":
        candidates = [item for item in candidates if item[0] in (0, 2, 3)]
    elif kind == "documentary":
        candidates = [item for item in candidates if item[0] in (0, 6)]
    elif kind == "variety":
        candidates = [item for item in candidates if item[0] in (0, 4)]
    elif kind == "anime":
        candidates = [item for item in candidates if item[0] in (0, 5)]
    return candidates


def _native_kind(row: dict, by_id: dict[str, dict]) -> str:
    """Use the native parent tree to disambiguate genre names such as 历史片."""
    parent_id = str(row.get("type_pid", "")).strip()
    visited = set()
    while parent_id and parent_id not in visited:
        visited.add(parent_id)
        parent = by_id.get(parent_id)
        if not parent:
            break
        kind = _kind(parent)
        if kind:
            return kind
        parent_id = str(parent.get("type_pid", "")).strip()
    return _kind(row)


def _filters(row: dict, wanted: str, kind: str, slots) -> list[dict]:
    output = []
    for field in row.get("filters", []) if isinstance(row.get("filters"), list) else []:
        if not isinstance(field, dict):
            continue
        key = str(field.get("key", "")).strip()
        title = (key + " " + str(field.get("name", ""))).lower()
        if not any(word in title for word in (
                "class", "genre", "type", "分类", "题材", "类型", "剧情")):
            continue
        for value in field.get("value", []) if isinstance(field.get("value"), list) else []:
            if not isinstance(value, dict):
                continue
            name = str(value.get("n") or value.get("v") or "").strip()
            actual = str(value.get("v", "")).strip()
            if actual and any((g, c) in _matching_slots(name, kind, slots)
                              for g, c in wanted):
                output.append({"key": key, "value": actual})
    # One route can carry multiple real native filter conditions.
    unique = {(item["key"], item["value"]): item for item in output}
    return list(unique.values())


def build_routes(site: dict) -> list[dict]:
    categories = site.get("xmintvCategories", [])
    if not isinstance(categories, list):
        return []
    slots = _category_slots()
    by_id = {
        str(row.get("type_id", "")).strip(): row
        for row in categories if isinstance(row, dict) and str(row.get("type_id", "")).strip()
    }
    routes: dict[tuple, dict] = {}
    for row in categories:
        if not isinstance(row, dict):
            continue
        # Older snapshots may contain sampled-content genre pseudo-rows.
        # They are not source-native category IDs and must never be published
        # as executable fixed-directory routes.
        if row.get("xmintvLocalGenre"):
            continue
        type_id = str(row.get("type_id", "")).strip()
        name = str(row.get("type_name", "")).strip()
        if not type_id or not name:
            continue
        kind = _native_kind(row, by_id)
        # Only source-native categories with a real ID are executable routes.
        # Sampled item genres and source filter options are metadata, not IDs;
        # they must not manufacture fixed-directory routes.
        for group_index, category_index in _matching_slots(name, kind, slots):
            route = {
                "group": group_index, "category": category_index, "id": type_id,
            }
            signature = (group_index, category_index, type_id)
            routes[signature] = route
    return list(routes.values())

def prepare_categories(categories: list[dict]) -> list[dict]:
    """One native tree shared by both modes, with stable fixed memberships."""
    import copy
    import vod_categories
    native = vod_categories.normalize([
        copy.deepcopy(row) for row in categories
        if isinstance(row, dict) and row.get("type_id") and row.get("type_name")
        and not row.get("xmintvLocalGenre")
    ])
    by_id = {str(row["type_id"]): row for row in native}
    parents = {str(row.get("type_pid", "")) for row in native}
    general = {"movie": "电影", "series": "电视剧", "variety": "综艺",
               "anime": "动漫", "documentary": "纪录片", "short": "短剧"}
    regions = {
        "国产剧": "国产", "内地剧": "国产", "大陆剧": "国产",
        "香港剧": "香港", "港剧": "香港", "港澳剧": "香港",
        "台湾剧": "台湾", "台剧": "台湾", "港台剧": "其他地区",
        "日本剧": "日本", "日剧": "日本", "韩国剧": "韩国", "韩剧": "韩国",
        "日韩剧": "日韩", "欧美剧": "欧美", "美国剧": "欧美", "美剧": "欧美",
        "泰国剧": "泰国", "泰剧": "泰国", "马泰剧": "马泰",
        "海外剧": "海外", "东南亚剧": "海外", "其他剧": "其他地区", "其他剧集": "其他地区",
    }
    shorts = {"穿越年代": "年代穿越", "反转爽文": "反转爽剧", "女恋总裁": "女频恋爱",
              "爽文短剧": "反转爽剧", "短剧大全": "全部"}
    for row in native:
        kind = row.get("xmintvMediaKind", "")
        # A genuine documentary/short subtype keeps its specific identity even
        # when the source places it below a broad movies/series directory.
        if not kind:
            kind = _native_kind(row, by_id)
        if kind:
            row["xmintvMediaKind"] = kind
        name = str(row["type_name"]).strip()
        membership = []
        def add(group, label):
            index = GROUP_IDS.index(group)
            if label in DIRECTORIES[index][1]:
                membership.append(group + "/" + label)
        leaf = str(row["type_id"]) not in parents
        if leaf and kind in general:
            add("general", "全部")
            add("general", general[kind])
        if kind == "movie":
            label = ALIASES.get(name, name)
            if leaf:
                add("film", label)
            if name in ("动漫电影", "动画电影", "动画片", "动漫片"):
                add("anime", "动漫电影")
        elif kind == "series":
            add("drama-region", regions.get(name, ""))
        elif kind in ("variety", "anime"):
            suffix = "综艺" if kind == "variety" else "动漫"
            label = name.removesuffix(suffix)
            label = {"国内": "大陆", "中国": "国产", "国漫": "国产", "日漫": "日本"}.get(label, label)
            add(kind, label)
        elif kind == "short":
            if leaf:
                add("short", "全部")
                label = name.removeprefix("短剧").removesuffix("短剧")
                add("short", name if name in DIRECTORIES[5][1]
                    else shorts.get(name, shorts.get(label, label)))
        elif kind == "documentary" and leaf:
            add("documentary", "全部")
        row["fixed"] = list(dict.fromkeys(membership))
    return native


def _pack_category(row: dict) -> dict:
    packed = {}
    for original, short in (
            ("type_id", "id"), ("type_name", "name"), ("type_pid", "pid"),
            ("xmintvMediaKind", "mkind"), ("xmintvGenres", "genres"),
            ("contentRating", "rate"), ("fixed", "fixed"),
            ("xmintvLocalGenre", "localGenre"), ("xmintvStartPage", "startPage")):
        if original in row and row[original] not in (None, "", []):
            packed[short] = row[original]
    filters = row.get("filters")
    if isinstance(filters, list):
        selected = []
        for field in filters:
            if not isinstance(field, dict):
                continue
            key = str(field.get("key", ""))
            name = str(field.get("name", ""))
            values = []
            for value in field.get("value", []) if isinstance(field.get("value"), list) else []:
                if isinstance(value, dict):
                    item = {}
                    if value.get("n") not in (None, ""):
                        item["name"] = value["n"]
                    if value.get("v") not in (None, ""):
                        item["value"] = value["v"]
                    if item:
                        values.append(item)
            if key and values:
                compact = {"key": key, "values": values}
                if name:
                    compact["name"] = name
                selected.append(compact)
        if selected:
            packed["filters"] = selected
    return packed


def compact(document: dict, mode: int = MODE_GROUPED) -> dict:
    if mode not in (MODE_GROUPED, MODE_SOURCE):
        raise ValueError("invalid VOD display mode")
    result = {"ver": WIRE_VERSION, "mode": mode, "spider": str(document.get("spider", ""))}
    result["sites"] = []
    for original in document.get("sites", []):
        if not isinstance(original, dict):
            continue
        site = {}
        for key in (
                "key", "name", "type", "api", "jar", "ext", "click", "hide",
                "lang", "style", "danmaku", "categories", "indexs", "timeout",
                "playUrl", "header", "headers", "searchable", "quickSearch",
                "filterable", "contentRating"):
            if key in original:
                site[SITE_KEYS.get(key, key)] = original[key]
        categories = prepare_categories(original.get("xmintvCategories", []))
        if isinstance(categories, list):
            site["cats"] = [
                _pack_category(row) for row in categories
                if isinstance(row, dict) and not row.get("xmintvLocalGenre")
            ]
        # Always rebuild executable routes from the current native category
        # tree. This also migrates old snapshots away from sampled/filter routes.
        # Memberships live on their native category; no duplicate route table.
        result["sites"].append(site)
    if any(len(key) > 12 for key in _all_keys(result)):
        raise ValueError("VOD wire key exceeds 12 characters")
    return result


def _all_keys(value):
    if isinstance(value, dict):
        for key, child in value.items():
            yield key
            yield from _all_keys(child)
    elif isinstance(value, list):
        for child in value:
            yield from _all_keys(child)


def _expand_route(route: dict) -> dict:
    """Migrate a last-good route from the previous short spelling if needed."""
    if not isinstance(route, dict):
        return route
    result = {ROUTE_KEYS.get(key, key): value for key, value in route.items()}
    filters = result.get("filters")
    if isinstance(filters, list):
        result["filters"] = [
            {
                "key": row.get("key", row.get("k", "")),
                "value": row.get("value", row.get("v", "")),
            }
            if isinstance(row, dict) else row
            for row in filters
        ]
    return result


def _expand_category(row: dict) -> dict:
    """Normalize either accepted last-good category spelling to source fields."""
    if not isinstance(row, dict):
        return {}
    item = {}
    for short, original in (
            ("id", "type_id"), ("i", "type_id"),
            ("name", "type_name"), ("n", "type_name"),
            ("pid", "type_pid"), ("p", "type_pid"),
            ("mkind", "xmintvMediaKind"), ("k", "xmintvMediaKind"),
            ("rate", "contentRating"), ("fixed", "fixed"),
            ("genres", "xmintvGenres"), ("g", "xmintvGenres"),
            ("localGenre", "xmintvLocalGenre"), ("l", "xmintvLocalGenre"),
            ("startPage", "xmintvStartPage"), ("pg", "xmintvStartPage")):
        if short in row and original not in item:
            item[original] = row[short]
    fields = row.get("filters", row.get("f", []))
    for field in fields if isinstance(fields, list) else []:
        if not isinstance(field, dict):
            continue
        values = field.get("values", field.get("v", []))
        normalized_values = []
        for value in values if isinstance(values, list) else []:
            if isinstance(value, dict):
                normalized_values.append({
                    "n": value.get("name", value.get("n", "")),
                    "v": value.get("value", value.get("v", "")),
                })
        item.setdefault("filters", []).append({
            "key": field.get("key", field.get("k", "")),
            "name": field.get("name", field.get("n", "")),
            "value": normalized_values,
        })
    return item


def expand(document: dict) -> dict:
    if document.get("ver") != WIRE_VERSION:
        return document
    result = {"spider": str(document.get("spider", "")),
              "mode": int(document.get("mode", MODE_GROUPED)),
              "sites": []}
    for compact_site in document.get("sites", []):
        if not isinstance(compact_site, dict):
            continue
        site = {}
        reverse = {value: key for key, value in SITE_KEYS.items()}
        for key, value in compact_site.items():
            if key in ("cats", "routes"):
                continue
            site[reverse.get(key, key)] = value
        categories = []
        for row in compact_site.get("cats", []):
            categories.append(_expand_category(row))
        site["xmintvCategories"] = categories
        result["sites"].append(site)
    for key in ("lives", "parses"):
        if key in document:
            result[key] = document[key]
    return result


def validate(document: dict) -> None:
    if document.get("ver") != WIRE_VERSION or document.get("mode") not in (0, 1):
        raise ValueError("invalid VOD wire header")
    sites = document.get("sites")
    if not isinstance(sites, list) or not sites:
        raise ValueError("empty VOD wire source list")
    for site in sites:
        if not isinstance(site, dict) or not site.get("key") or not site.get("api"):
            raise ValueError("invalid VOD wire source")
        for category in site.get("cats", []):
            if isinstance(category, dict) and any(
                    key in category for key in ("i", "n", "p", "k", "g", "l", "pg", "f")):
                raise ValueError("legacy compact category keys are not publishable")
            if category.get("rate") not in ("adult", "noadult"):
                raise ValueError("native category must carry its effective rating")
            valid = {group + "/" + label for group, (_, labels) in zip(GROUP_IDS, DIRECTORIES)
                     for label in labels}
            if any(key not in valid for key in category.get("fixed", [])):
                raise ValueError("unknown fixed category identity")
        if "routes" in site:
            raise ValueError("duplicate route tables are not publishable")
        for route in site.get("routes", []):
            if isinstance(route, dict) and any(
                    key in route for key in ("g", "c", "i", "l", "f", "p")):
                raise ValueError("legacy compact route keys are not publishable")
            if isinstance(route, dict):
                native_ids = {
                    str(category.get("id", "")).strip()
                    for category in site.get("cats", [])
                    if isinstance(category, dict)
                }
                if not route.get("id") or str(route.get("id")).strip() not in native_ids:
                    raise ValueError("fixed route must reference a native category ID")
                if any(key in route for key in ("filters", "match", "label", "page")):
                    raise ValueError("fixed route cannot contain synthetic filters or item checks")
    for key in _all_keys(document):
        if len(key) > 12:
            raise ValueError(f"VOD wire key exceeds 12 characters: {key}")


if __name__ == "__main__":
    import sys
    source, target = sys.argv[1:3]
    raw = json.loads(open(source, encoding="utf-8").read())
    out = compact(raw, int(sys.argv[3]) if len(sys.argv) > 3 else 0)
    validate(out)
    open(target, "w", encoding="utf-8").write(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
