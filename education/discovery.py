"""Bounded public-page discovery; discovered links never imply playable lessons."""
import hashlib
import argparse
import json
import re
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path
from collections import deque
from html.parser import HTMLParser

from classification import normalize
from media import candidates
from media import restricted, protected


def field(value, path):
    """Resolve explicit dot-separated object keys; never execute expressions."""
    for key in path.split(".") if path else []:
        if not isinstance(value, dict) or key not in value:
            return None
        value = value[key]
    return value


def unavailable(value):
    """Check this catalog node without rejecting independent public siblings."""
    if not isinstance(value, dict):
        return False
    flags = {key: value[key] for key in (
        "encrypt", "encrypted", "encryption", "custom_properties") if key in value}
    return restricted(value) or protected(flags)


def mapped_lessons(document, mapping):
    """Normalize an explicitly mapped lesson directory without a fake course."""
    if not isinstance(mapping, dict):
        raise ValueError("Lesson mapping must be an object")
    for key in ("lessonsPath", "mediaPath"):
        if key in mapping and not isinstance(mapping[key], str):
            raise ValueError("Lesson paths must be strings")
    fields = mapping.get("lessonFields", {})
    if not isinstance(fields, dict) or any(
            not isinstance(key, str) or not isinstance(path, str)
            for key, path in fields.items()):
        raise ValueError("Lesson fields must contain string paths")
    if unavailable(document):
        raise ValueError("Lesson directory requires restricted access")
    lessons = field(document, mapping.get("lessonsPath", "lessons"))
    if not isinstance(lessons, list) or len(lessons) > 5000:
        raise ValueError("Mapped course requires at most 5000 lesson records")
    result, identities = [], set()
    for position, lesson in enumerate(lessons):
        if not isinstance(lesson, dict) or unavailable(lesson):
            continue
        row = {key: field(lesson, path) for key, path in fields.items()
               if key in ("id", "title", "unit", "sourceUrl", "publishedAt")}
        if any(not isinstance(row.get(key), str) or not row[key].strip()
               for key in ("id", "title")):
            raise ValueError("Mapped lesson requires an explicit ID and title")
        row = {key: value.strip() for key, value in row.items()
               if isinstance(value, str)}
        for key in ("unitOrder", "lessonOrder"):
            if key in fields:
                value = field(lesson, fields[key])
                if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                    raise ValueError("Mapped lesson order must be a nonnegative integer")
                row[key] = value
        if "chapterIds" in fields:
            value = field(lesson, fields["chapterIds"])
            if not isinstance(value, list) or any(
                    not isinstance(ident, str) or not ident.strip() for ident in value):
                raise ValueError("Mapped chapter IDs must be explicit nonempty strings")
            row["chapterIds"] = list(dict.fromkeys(ident.strip() for ident in value))
        if row["id"] in identities:
            raise ValueError("Mapped course contains duplicate lesson IDs")
        identities.add(row["id"])
        row["candidates"] = candidates(field(lesson, mapping.get("mediaPath", "media")))
        row.setdefault("lessonOrder", position)
        result.append(row)
    return result


def collect_lessons(address, mapping, fetch):
    """Collect same-host public lesson pages; partial directories never look complete."""
    canonical = mapping is None
    if canonical:
        mapping = {}
    if not isinstance(mapping, dict):
        raise ValueError("Lesson mapping must be an object")
    paging = mapping.get("pagination", {})
    if not isinstance(paging, dict):
        raise ValueError("Lesson pagination must be an object")
    next_path = paging.get("nextPath")
    if next_path is not None and (not isinstance(next_path, str) or not next_path):
        raise ValueError("Lesson nextPath must be a nonempty string")
    maximum = max(1, min(int(paging.get("maxPages", 1)), 100))
    address = link_url("", address)
    if not address:
        raise ValueError("Invalid public lesson directory URL")
    host = urllib.parse.urlsplit(address).hostname
    result, seen, identities = [], set(), set()
    while address:
        if address in seen or len(seen) >= maximum:
            raise ValueError("Lesson pagination incomplete or cyclic")
        seen.add(address)
        body, final, _ = fetch(address)
        if not link_url("", final) or urllib.parse.urlsplit(final).hostname != host:
            raise ValueError("Lesson directory redirect left its configured host")
        document = json.loads(body)
        if canonical:
            if unavailable(document):
                raise ValueError("Lesson directory requires restricted access")
            page = document.get("lessons") if isinstance(document, dict) else None
            if not isinstance(page, list) or len(page) > 5000:
                raise ValueError("Lesson directory requires at most 5000 lessons")
            if any(not isinstance(row, dict)
                   or not isinstance(row.get("id"), str) or not row["id"].strip()
                   or not isinstance(row.get("title"), str) or not row["title"].strip()
                   for row in page):
                raise ValueError("Lesson directory requires explicit lesson IDs and titles")
            page = [dict(row) for row in page if not unavailable(row)]
        else:
            page = mapped_lessons(document, mapping)
        if len({row["id"] for row in page}) != len(page):
            raise ValueError("Lesson directory contains duplicate lesson IDs")
        if identities.intersection(row["id"] for row in page):
            raise ValueError("Lesson pages contain duplicate lesson IDs")
        if len(result) + len(page) > 5000:
            raise ValueError("Lesson directory exceeds 5000 records")
        for row in page:
            if row.get("sourceUrl"):
                row["sourceUrl"] = link_url(final, row["sourceUrl"]) or ""
            if canonical:
                row.setdefault("lessonOrder", len(result))
            elif "lessonOrder" not in mapping.get("lessonFields", {}):
                row["lessonOrder"] = len(result)
            result.append(row)
            identities.add(row["id"])
        raw_next = field(document, next_path) if next_path else None
        if raw_next is None or raw_next == "":
            break
        address = link_url(final, raw_next)
        if not address or urllib.parse.urlsplit(address).hostname != host:
            raise ValueError("Lesson pagination left its configured host")
    return result


def mapped_catalog(document, mapping):
    """Map explicit public JSON fields without guessing classification or media."""
    if not isinstance(mapping, dict):
        raise ValueError("Mapped catalog configuration must be an object")
    for key in ("coursesPath", "lessonsPath", "mediaPath", "remoteLessonsPath"):
        if key in mapping and not isinstance(mapping[key], str):
            raise ValueError("Mapped catalog paths must be strings")
    for key in ("fields", "lessonFields"):
        value = mapping.get(key, {})
        if not isinstance(value, dict) or any(
                not isinstance(name, str) or not isinstance(path, str)
                for name, path in value.items()):
            raise ValueError("Mapped catalog fields must contain string paths")
    if unavailable(document):
        return []
    rows = field(document, mapping.get("coursesPath", "courses"))
    if not isinstance(rows, list) or len(rows) > 10000:
        raise ValueError("Mapped catalog requires at most 10000 course records")
    namespace = mapping.get("id")
    if not isinstance(namespace, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", namespace):
        raise ValueError("Mapped catalog requires a source namespace")
    fields = mapping.get("fields", {})
    required = ("id", "title", "grade", "subject", "edition", "term")
    allowed = (*required, "province", "city", "district", "schoolYear", "sourceUrl",
               "cover", "volume", "module", "mappingEvidence", "yearEvidence",
               "lessonsSource")
    result, seen = [], set()
    for raw in rows:
        if not isinstance(raw, dict) or unavailable(raw):
            continue
        course = {key: field(raw, path) for key, path in fields.items()
                  if key in allowed and isinstance(path, str)}
        if any(not isinstance(course.get(key), str) or not course[key].strip()
               for key in required):
            raise ValueError("Mapped catalog requires explicit course classification")
        course = {key: value.strip() for key, value in course.items()
                  if isinstance(value, str)}
        course["id"] = namespace + ":" + course["id"]
        if course["id"] in seen:
            raise ValueError("Mapped catalog contains duplicate course IDs")
        seen.add(course["id"])
        lessons = field(raw, mapping.get("lessonsPath", "lessons"))
        if lessons is None and course.get("lessonsSource"):
            lessons = []
            course["lessonMapping"] = {
                key: mapping[key] for key in ("lessonFields", "mediaPath") if key in mapping}
            course["lessonMapping"]["lessonsPath"] = mapping.get("remoteLessonsPath", "lessons")
            if "lessonPagination" in mapping:
                course["lessonMapping"]["pagination"] = mapping["lessonPagination"]
        normalized = mapped_lessons(
            {"lessons": lessons}, {**mapping, "lessonsPath": "lessons"})
        course.update(source=mapping.get("name", namespace), lessons=normalized)
        course.setdefault("province", "全国通用教材")
        course.setdefault("schoolYear", "未标注学年")
        result.append(normalize(course))
    return result


def link_url(base, value):
    if not isinstance(value, str) or not value.strip():
        return None
    url = urllib.parse.urldefrag(urllib.parse.urljoin(base, value.strip()))[0]
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
        return None
    # Never replay authentication parameters from a discovered directory.
    if any(re.search(r"token|auth|secret|password|signature|cookie", key, re.I)
           for key, _ in urllib.parse.parse_qsl(parsed.query)):
        return None
    return url


def resolve_course_links(course, base):
    """Resolve only explicit directory links, never synthesize media endpoints."""
    course["sourceUrl"] = link_url(base, course.get("sourceUrl")) or base
    if course.get("lessonsSource"):
        address = link_url(course["sourceUrl"], course["lessonsSource"])
        if not address:
            raise ValueError("Invalid public lesson directory URL")
        course["lessonsSource"] = address
    for lesson in course.get("lessons", []):
        if lesson.get("sourceUrl"):
            lesson["sourceUrl"] = link_url(course["sourceUrl"], lesson["sourceUrl"]) or ""


def collect_catalog(mapping, fetch):
    """Collect explicitly mapped public pages within one bounded host scope."""
    if not isinstance(mapping, dict):
        raise ValueError("Catalog configuration must be an object")
    url = link_url("", mapping.get("url"))
    if not url:
        raise ValueError("Catalog requires a public HTTP URL")
    hosts = {urllib.parse.urlsplit(url).hostname}
    extra_hosts = mapping.get("allowedHosts", [])
    if not isinstance(extra_hosts, list) or any(
            not isinstance(host, str) or not host or "/" in host or ":" in host
            for host in extra_hosts):
        raise ValueError("Catalog allowedHosts must contain host names")
    hosts.update(extra_hosts)
    paging = mapping.get("pagination", {})
    if not isinstance(paging, dict):
        raise ValueError("Catalog pagination must be an object")
    next_path = paging.get("nextPath")
    if next_path is not None and (not isinstance(next_path, str) or not next_path):
        raise ValueError("Catalog nextPath must be a nonempty string")
    maximum = max(1, min(int(paging.get("maxPages", 1)), 100))
    courses, seen, course_ids = [], set(), set()
    report = {"pages": 0, "complete": False, "errors": []}
    while url and report["pages"] < maximum:
        if url in seen:
            report["errors"].append({"type": "PaginationCycle"})
            break
        seen.add(url)
        try:
            body, final, _ = fetch(url)
            if not link_url("", final) or urllib.parse.urlsplit(final).hostname not in hosts:
                raise ValueError("Catalog redirect left configured public hosts")
            document = json.loads(body)
            if unavailable(document):
                raise ValueError("Catalog page requires restricted access")
            page = mapped_catalog(document, mapping)
            for course in page:
                resolve_course_links(course, final)
            if course_ids.intersection(row["id"] for row in page):
                raise ValueError("Catalog pages contain duplicate course IDs")
            if len(courses) + len(page) > 10000:
                raise ValueError("Catalog exceeds 10000 courses")
            courses.extend(page)
            course_ids.update(row["id"] for row in page)
            report["pages"] += 1
            raw_next = field(document, next_path) if next_path else None
            if raw_next is None or raw_next == "":
                report["complete"] = True
                break
            target = link_url(final, raw_next)
            if not target or urllib.parse.urlsplit(target).hostname not in hosts:
                raise ValueError("Catalog pagination left configured public hosts")
            url = target
        except Exception as error:
            report["errors"].append({"type": type(error).__name__,
                                    "httpStatus": getattr(error, "code", None)})
            break
    report["courseCount"] = len(courses)
    report["budgetExhausted"] = not report["complete"] and not report["errors"]
    return courses, report


def record_link(links, url):
    parsed = urllib.parse.urlsplit(url)
    links.add(urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", "")))


def json_links(value, mapping):
    if restricted(value) or (isinstance(value, dict)
                             and protected({"custom_properties": value.get("custom_properties")})):
        return []
    rows = field(value, mapping.get("itemsPath", ""))
    if isinstance(rows, str) and mapping.get("split") == ",":
        rows = rows.split(",")
    if not isinstance(rows, list):
        return []
    found = []
    for row in rows[:2000]:
        if restricted(row) or protected(row):
            continue
        link = field(row, mapping.get("urlPath", ""))
        if isinstance(link, str):
            if mapping.get("urlPrefix"):
                link = mapping["urlPrefix"] + urllib.parse.quote(link, safe="")
            found.append(link)
    return found


def discover_json(source, fetch, report, links, hosts, seen, budget, courses=None):
    """Public JSON catalogs/search APIs share the source's existing request cap."""
    jobs = []
    for mapping in source.get("jsonCatalogs", [])[:16]:
        endpoint = link_url("", mapping["url"])
        if not endpoint or urllib.parse.urlsplit(endpoint).hostname not in hosts:
            raise ValueError("JSON endpoint must use an explicitly allowed host")
        search = mapping.get("search")
        terms = search.get("terms", [])[:12] if search else [None]
        if search and (not isinstance(search.get("parameter"), str)
                       or not search["parameter"]):
            raise ValueError("Search parameter missing")
        for term in terms:
            if search and (not isinstance(term, str) or not term.strip()):
                raise ValueError("Search term must be explicit text")
            jobs.append((endpoint, mapping, term, 0, 0))
    cursor = 0
    while cursor < len(jobs) and report["attempted"] < budget:
        url, mapping, term, page, level = jobs[cursor]
        cursor += 1
        paging = mapping.get("pagination", {})
        params = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        if mapping.get("search"):
            params[mapping["search"]["parameter"]] = term
        if paging.get("parameter"):
            params[paging["parameter"]] = str(int(paging.get("start", 1)) + page)
        parsed = urllib.parse.urlsplit(url)
        url = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path,
                                      urllib.parse.urlencode(params), ""))
        if not link_url("", url) or url in seen:
            continue
        seen.add(url)
        report["attempted"] += 1
        try:
            body, final, _ = fetch(url)
            if not link_url("", final) or urllib.parse.urlsplit(final).hostname not in hosts:
                raise ValueError("JSON redirect left configured public education hosts")
            value = json.loads(body)
            report["pages"] += 1
            if restricted(value) or (isinstance(value, dict)
                                     and protected({"custom_properties": value.get("custom_properties")})):
                report["restrictedResponses"] += 1
                continue
            report["jsonPages"] += 1
            mapped_count = 0
            if mapping.get("search"):
                report["searchPages"] += 1
            if "courseMapping" in mapping:
                if courses is None:
                    raise ValueError("Course mapping requires a collection target")
                configured = mapping["courseMapping"]
                if not isinstance(configured, dict):
                    raise ValueError("JSON courseMapping must be an object")
                mapped = mapped_catalog(value, {
                    **configured, "id": source["id"],
                    "name": source.get("name", source["id"])})
                for course in mapped:
                    resolve_course_links(course, final)
                known = {course["id"] for course in courses}
                if known.intersection(course["id"] for course in mapped):
                    raise ValueError("JSON discovery contains duplicate course IDs")
                if len(courses) + len(mapped) > 10000:
                    raise ValueError("JSON discovery exceeds 10000 courses")
                for course in mapped:
                    if course["id"] not in known:
                        courses.append(course)
                        known.add(course["id"])
                        report["courses"] += 1
                mapped_count = len(mapped)
            found = json_links(value, mapping)
            for raw in found:
                target = link_url(final, raw)
                if target and len(links) < 2000:
                    record_link(links, target)
                    if mapping.get("nextCatalog") and urllib.parse.urlsplit(target).hostname in hosts:
                        if level < 3:
                            jobs.append((target, mapping["nextCatalog"], None, 0, level + 1))
                        else:
                            report["paginationTruncated"] = True
            next_path = paging.get("nextPath")
            if next_path:
                target = link_url(final, field(value, next_path))
                if target and urllib.parse.urlsplit(target).hostname in hosts:
                    if page + 1 < max(1, min(int(paging.get("maxPages", 1)), 100)):
                        jobs.append((target, mapping, term, page + 1, level))
                    else:
                        report["paginationTruncated"] = True
            elif paging.get("parameter") and (found or mapped_count):
                if page + 1 < max(1, min(int(paging.get("maxPages", 1)), 100)):
                    jobs.append((url, mapping, term, page + 1, level))
                else:
                    report["paginationTruncated"] = True
        except Exception as error:
            report["errors"].append({"host": parsed.hostname, "path": parsed.path,
                                    "type": type(error).__name__,
                                    "httpStatus": getattr(error, "code", None)})
    return cursor < len(jobs)


class Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links, self.media, self.schemas = [], [], []
        self.title, self.heading = [], False
        self.schema = None
        self.json_documents = []
        self.script_json = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a" and attrs.get("href"):
            self.links.append(attrs["href"])
        if tag in ("video", "source") and attrs.get("src"):
            self.media.append(attrs["src"])
        if tag == "title":
            self.heading = True
        if tag == "script" and attrs.get("type", "").lower() == "application/ld+json":
            self.schema = []
        if tag == "script" and attrs.get("type", "").lower() == "application/json":
            self.script_json = []

    def handle_data(self, data):
        if self.heading:
            self.title.append(data)
        if self.schema is not None:
            self.schema.append(data)
        if self.script_json is not None:
            self.script_json.append(data)

    def handle_endtag(self, tag):
        if tag == "title":
            self.heading = False
        if tag == "script" and self.schema is not None:
            try:
                self.schemas.append(json.loads("".join(self.schema)))
            except ValueError:
                pass
            self.schema = None
        if tag == "script" and self.script_json is not None:
            try:
                self.json_documents.append(json.loads("".join(self.script_json)))
            except ValueError:
                pass
            self.script_json = None


def collect(options, fetch):
    result, sources = [], []
    for source in options.get("sources", []):
        if not source.get("enabled", True):
            continue
        report = {"id": source["id"], "pages": 0, "attempted": 0,
                  "discovered": [], "courses": 0, "errors": [],
                  "jsonPages": 0, "searchPages": 0, "embeddedJsonLinks": 0,
                  "restrictedResponses": 0, "paginationTruncated": False}
        sources.append(report)
        hosts = {urllib.parse.urlsplit(url).hostname for url in source.get("seeds", [])}
        hosts.update(urllib.parse.urlsplit(url).hostname for url in source.get("sitemaps", []))
        hosts.update(source.get("allowedHosts", []))
        queue = deque((url, 0) for url in source.get("seeds", []))
        queue.extend((url, 0) for url in source.get("sitemaps", []))
        seen, links = set(), set()
        budget = max(1, min(int(source.get("maxPages", 8)), 100))
        depth_limit = max(0, min(int(source.get("maxDepth", 1)), 3))
        pattern = re.compile(source.get("followPattern", r"$^"))
        try:
            json_pending = discover_json(source, fetch, report, links, hosts, seen, budget, result)
        except (KeyError, TypeError, ValueError) as error:
            json_pending = False
            report["errors"].append({"type": type(error).__name__, "stage": "json-config"})
        while queue and report["attempted"] < budget:
            url, depth = queue.popleft()
            parsed = urllib.parse.urlsplit(url)
            if not link_url("", url) or parsed.hostname not in hosts or url in seen:
                continue
            seen.add(url)
            report["attempted"] += 1
            try:
                body, final, _ = fetch(url)
                if not link_url("", final) or urllib.parse.urlsplit(final).hostname not in hosts:
                    raise ValueError("Redirect left configured education hosts")
                report["pages"] += 1
                # XML sitemaps are public discovery data, never media evidence.
                if body.lstrip().startswith((b"<?xml", b"<urlset", b"<sitemapindex")):
                    root = ET.fromstring(body)
                    if root.tag.rsplit("}", 1)[-1] not in ("urlset", "sitemapindex"):
                        raise ValueError("Unsupported discovery XML")
                    for loc in root.iter():
                        if loc.tag.rsplit("}", 1)[-1] != "loc" or not loc.text:
                            continue
                        absolute = link_url(final, loc.text.strip())
                        if not absolute:
                            continue
                        target = urllib.parse.urlsplit(absolute)
                        if (target.scheme not in ("https", "http")
                                or target.username or target.password):
                            continue
                        links.add(urllib.parse.urlunsplit(
                            (target.scheme, target.netloc, target.path, "", "")))
                        if (depth < depth_limit and target.hostname in hosts
                                and (root.tag.rsplit("}", 1)[-1] == "sitemapindex"
                                     or pattern.search(target.path))):
                            queue.append((absolute, depth + 1))
                        if len(links) >= 2000:
                            break
                    continue
                page = Page()
                page.feed(body.decode(source.get("encoding", "utf-8"), errors="replace"))
                embedded = []
                for document in page.json_documents[:16]:
                    for mapping in source.get("embeddedJson", [])[:16]:
                        if not isinstance(mapping, dict):
                            raise ValueError("Embedded JSON mapping must be an object")
                        if "courseMapping" in mapping:
                            configured = mapping["courseMapping"]
                            if not isinstance(configured, dict):
                                raise ValueError("Embedded courseMapping must be an object")
                            mapped = mapped_catalog(document, {
                                **configured, "id": source["id"],
                                "name": source.get("name", source["id"])})
                            known = {course["id"] for course in result}
                            if known.intersection(course["id"] for course in mapped):
                                raise ValueError("Embedded JSON contains duplicate course IDs")
                            if len(result) + len(mapped) > 10000:
                                raise ValueError("Embedded JSON exceeds 10000 courses")
                            for course in mapped:
                                resolve_course_links(course, final)
                            result.extend(mapped)
                            report["courses"] += len(mapped)
                        embedded.extend(json_links(document, mapping))
                report["embeddedJsonLinks"] += len(embedded)
                for link in page.links + embedded:
                    absolute = link_url(final, link)
                    if not absolute:
                        continue
                    target = urllib.parse.urlsplit(absolute)
                    if target.scheme not in ("https", "http") or target.username or target.password:
                        continue
                    # Queries may contain transient tokens; discovery output only keeps paths.
                    links.add(urllib.parse.urlunsplit((target.scheme, target.netloc, target.path, "", "")))
                    if depth < depth_limit and target.hostname in hosts and pattern.search(target.path):
                        queue.append((absolute, depth + 1))
                    if len(links) >= 2000:
                        break
                metadata = source.get("course", {})
                # A site's identity is not evidence for assigning grades to all its pages.
                if source.get("mode") != "collect" or not all(
                        metadata.get(k) for k in ("grade", "subject", "edition", "term")):
                    continue
                title = " ".join(page.title).strip()
                if not title or not re.search(source.get("lessonTitlePattern", r"$^"), title):
                    continue
                media = [{"url": urllib.parse.urljoin(final, path)} for path in page.media]
                for schema in page.schemas:
                    media.extend(candidates(schema))
                media = list({item["url"]: item for item in media}.values())[:8]
                if not media:
                    continue
                ident = source["id"] + ":" + hashlib.sha256(final.encode()).hexdigest()[:24]
                result.append(normalize({**metadata, "id": ident, "title": title,
                    "province": metadata.get("province", "全国通用教材"),
                    "source": source.get("name", source["id"]), "sourceUrl": final,
                    "schoolYear": metadata.get("schoolYear", "未标注学年"),
                    "lessons": [{"id": ident, "title": title, "sourceUrl": final,
                                 "unit": metadata.get("unit", ""), "candidates": media}]}))
                report["courses"] += 1
            except Exception as error:
                # Never publish signed page URLs or arbitrary exception text.
                report["errors"].append({"host": parsed.hostname, "path": parsed.path,
                                         "type": type(error).__name__,
                                         "httpStatus": getattr(error, "code", None)})
        report["discoveredCount"] = len(links)
        report["reportTruncated"] = len(links) > 500
        report["linkLimitReached"] = len(links) >= 2000
        report["discovered"] = sorted(links)[:500]
        report["budgetExhausted"] = bool(queue) or json_pending
    return result, {"sources": sources, "policy": "discovered links are unverified; no playback claim"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("sources.json"))
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    from update import atomic, fetch, now
    options = json.loads(args.config.read_text(encoding="utf-8-sig")).get("publicDiscovery", {})
    courses, report = collect(options, lambda url: fetch(url, total_seconds=12))
    # Qualification and publication remain the publisher's responsibility.
    report.update(checkedAt=now().isoformat(), unverifiedCourseCount=len(courses))
    atomic(args.report, report)
    print(json.dumps({"sources": len(report["sources"]),
                      "attempted": sum(s["attempted"] for s in report["sources"]),
                      "errors": sum(len(s["errors"]) for s in report["sources"]),
                      "report": str(args.report)}))


if __name__ == "__main__":
    main()
