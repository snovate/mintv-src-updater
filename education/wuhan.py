"""Bounded collection of the publicly advertised Wuhan classroom archive."""
import datetime as dt
import json
import urllib.parse

from classification import GRADES

PAGE = "https://sky.wuhaneduyun.cn/"
API = PAGE + "sky-ajax"
SUBJECTS = {"语文", "数学", "英语", "物理", "化学", "生物", "生物学",
            "历史", "地理", "道德与法治", "思想政治", "政治", "科学"}


def collect(options, fetch, checkpoint=None):
    from html.parser import HTMLParser

    class Filters(HTMLParser):
        def __init__(self):
            super().__init__()
            self.weeks = []

        def handle_starttag(self, tag, attrs):
            row = dict(attrs)
            if tag == "a" and row.get("ym") and row.get("index", "").isdigit():
                self.weeks.append(row["index"])

    body, final, _ = fetch(PAGE)
    if urllib.parse.urlsplit(final).hostname != "sky.wuhaneduyun.cn":
        raise ValueError("Wuhan classroom redirected outside its public portal")
    parser = Filters()
    parser.feed(body.decode("utf-8"))
    weeks = list(dict.fromkeys(parser.weeks))
    requested = options.get("weeks", [])
    weeks = [week for week in weeks if not requested or week in {str(w) for w in requested}]
    budget = max(1, min(int(options.get("maxRequests", 12)), 252))
    checkpoint = checkpoint if checkpoint is not None else {}
    jobs = [(week, grade) for week in weeks for grade in range(1, 13)]
    previous = checkpoint.get("nextCatalog")
    keys = [f"{week}:{grade}" for week, grade in jobs]
    start = keys.index(previous) if previous in keys else 0
    selected = (jobs[start:] + jobs[:start])[:budget]
    report = {"attempted": 0, "rows": 0, "instructionalRows": 0,
              "explicitMedia": 0, "webOnlyRows": 0, "invalidRows": 0, "errors": [],
              "archiveYears": [], "truncated": len(jobs) > len(selected),
              "catalogs": [], "remainingCatalogs": max(0, len(jobs) - len(selected)),
              "policy": "Public archive; no inferred current textbook adoption"}
    groups, seen, years = {}, set(), set()
    for week, grade in selected:
            report["catalogs"].append(f"wuhan-{grade}-{week}")
            query = urllib.parse.urlencode(
                {"get": f"areaCode-420102_grade-{grade}_weekId-{week}"})
            url = API + "?" + query
            report["attempted"] += 1
            try:
                raw, resolved, _ = fetch(url)
                if urllib.parse.urlsplit(resolved).hostname != "sky.wuhaneduyun.cn":
                    raise ValueError("Wuhan list redirected outside public portal")
                payload = json.loads(raw)
                if payload.get("code") != "000000" or not isinstance(payload.get("list"), list):
                    raise ValueError("Unrecognized public classroom response")
                for row in payload["list"]:
                    report["rows"] += 1
                    if not isinstance(row, dict):
                        report["invalidRows"] += 1
                        continue
                    if row.get("subject") not in SUBJECTS or not row.get("id") or not row.get("name"):
                        continue
                    ident = str(row["id"])
                    if str(row.get("grade")) != str(grade) or ident in seen:
                        continue
                    try:
                        timestamp = row["startTime"]
                        if isinstance(timestamp, bool):
                            raise ValueError("Invalid classroom timestamp")
                        year = dt.datetime.fromtimestamp(
                            int(timestamp), dt.timezone.utc).year
                        if not isinstance(row["name"], str):
                            raise ValueError("Invalid classroom title")
                        player_url = row.get("speUrl") or ""
                        if not isinstance(player_url, str):
                            raise ValueError("Invalid classroom player")
                        player = urllib.parse.urlsplit(player_url)
                    except (ValueError, TypeError, KeyError, OverflowError, OSError):
                        report["invalidRows"] += 1
                        continue
                    seen.add(ident)
                    report["instructionalRows"] += 1
                    years.add(year)
                    # Only accept a media URL explicitly supplied in the public player link.
                    values = urllib.parse.parse_qs(player.query).get("video", [])
                    candidates = []
                    if player.hostname == "sky.wuhaneduyun.cn" and player.path == "/mp4.html":
                        for value in values[:1]:
                            media = urllib.parse.urlsplit(value)
                            if (media.scheme in ("https", "http") and media.hostname
                                    and not media.username and not media.password
                                    and media.path.lower().endswith((".mp4", ".m3u8"))):
                                encoded = urllib.parse.urlunsplit((
                                    media.scheme, media.netloc,
                                    urllib.parse.quote(media.path, safe="/%:@"),
                                    urllib.parse.quote(media.query, safe="=&%/:?@,+"), ""))
                                candidates.append({"url": encoded, "label": "公开历史课堂",
                                                   "allowFullFileProbe": True})
                    report["explicitMedia"] += bool(candidates)
                    report["webOnlyRows"] += not bool(candidates)
                    key = (grade, row["subject"], year)
                    if key not in groups:
                        groups[key] = {
                            "id": f"wuhan-archive-420102-{grade}-{row['subject']}-{year}",
                            "title": f"武汉公开历史课堂 · {GRADES[grade - 1]} · {row['subject']} · {year}",
                            "grade": GRADES[grade - 1], "subject": row["subject"],
                            "province": "全国通用教材", "city": "", "district": "",
                            "edition": "未标注版本", "term": "未标注册次",
                            "schoolYear": "未标注学年", "source": "武汉教育云公开历史课堂",
                            "sourceUrl": PAGE, "scope": f"{year}年江岸区公开历史课程，非当前教材采用证明",
                            "lessons": [],
                        }
                    groups[key]["lessons"].append({
                        "id": "wuhan-" + str(row["id"]), "title": row["name"].strip(),
                        "unit": "公开历史课堂", "candidates": candidates,
                        "discoveryErrors": [] if candidates else ["No explicit public media; webpage is not a stream"],
                    })
            except (ValueError, TypeError, KeyError, OSError) as error:
                # Do not retain query strings or third-party playback tokens.
                report["errors"].append({"catalog": f"wuhan-{grade}-{week}",
                                         "error": type(error).__name__})
    if jobs:
        checkpoint["nextCatalog"] = keys[(start + len(selected)) % len(jobs)]
    else:
        checkpoint.pop("nextCatalog", None)
    # A bounded archive refresh is not an authoritative replacement of every week.
    incomplete = bool(requested or report["truncated"] or report["errors"]
                      or report["invalidRows"])
    for course in groups.values():
        course["collectionIncomplete"] = incomplete
    report["archiveYears"] = sorted(years)
    return list(groups.values()), report
