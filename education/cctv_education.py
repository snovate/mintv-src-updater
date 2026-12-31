"""Read public CCTV teaching lessons through the education website's APIs."""
import concurrent.futures
import json
import re
import time
import urllib.error
import urllib.parse
from html.parser import HTMLParser

ALBUMS = "https://api.cntv.cn/newVideoset/getVideoAlbumListByPrimaryPageId"
LESSONS = "https://api.cntv.cn/NewVideo/getVideoListByAlbumIdNew"
VIDEO = "https://vdn.apps.cntv.cn/api/getHttpVideoInfo.do"
DEFAULT_PAGES = (
    "PAGEhYdXU1ZOG9iGaOzbfhr5201126",
    "PAGEfpnjs3ulee3yz9opTCq7201126",
)
ALBUM_PAGE_SIZE = 50
LESSON_PAGE_SIZE = 20
SUBJECTS = ("语文", "数学", "英语", "物理", "化学", "生物", "历史", "地理",
            "政治", "道德与法治", "科学", "音乐", "美术", "信息科技")
EDITIONS = ("人教版", "北师大版", "人美版", "苏教版", "沪教版", "浙教版",
            "冀教版", "湘教版", "鄂教版", "外研版", "译林版", "统编版")


def title_edition(title):
    """Retain only a single explicitly named edition, never infer adoption."""
    matches = [edition for edition in EDITIONS if edition in title]
    return matches[0] if len(matches) == 1 else "未标注版本"


class TeachingLinks(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows, self.catalogs, self.href, self.text = [], [], None, []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.href = dict(attrs).get("href")
            if self.href:
                self.catalogs.append(self.href)
            self.text = []

    def handle_data(self, value):
        if self.href:
            self.text.append(value)

    def handle_endtag(self, tag):
        if tag == "a":
            title = "".join(self.text).strip()
            if self.href and ("同上一堂课" in title or title == "少儿美术课堂"):
                self.rows.append((self.href, title))
            self.href, self.text = None, []


def discover_albums(entries, fetch, max_details=48, checkpoint=None):
    """Follow only explicitly labelled official teaching pages, not general videos."""
    albums, links, errors = {}, {}, []
    for entry in entries[:16]:
        parsed = urllib.parse.urlsplit(entry)
        if parsed.scheme != "https" or parsed.hostname != "edu.cctv.com":
            raise ValueError("CCTV catalog requires an official HTTPS education page")
        try:
            body, final, _ = fetch(entry)
            if urllib.parse.urlsplit(final).hostname != "edu.cctv.com":
                raise ValueError("Catalog redirect left official education host")
            parser = TeachingLinks()
            parser.feed(body.decode("utf-8", errors="replace"))
            for href, title in parser.rows:
                url = urllib.parse.urljoin(final, href)
                target = urllib.parse.urlsplit(url)
                if (target.scheme == "https" and target.hostname == "edu.cctv.com"
                        and re.fullmatch(r"/\d{4}/\d{2}/\d{2}/VIDE[A-Za-z0-9]+\.shtml", target.path)
                        and not target.query):
                    links[url] = title
        except Exception as error:
            errors.append({"stage": "catalog", "type": type(error).__name__})
    checkpoint = checkpoint if checkpoint is not None else {}
    attempts = checkpoint.get("catalogAttempts", {})
    if not isinstance(attempts, dict):
        attempts = {}
    attempts = {url: value for url, value in attempts.items()
                if url in links and isinstance(value, int) and not isinstance(value, bool)}
    selected = sorted(links.items(), key=lambda item: (attempts.get(item[0], 0), item[0]))[
        :max(0, min(100, max_details))]
    sequence = max(attempts.values(), default=0)
    for url, title in selected:
        sequence += 1
        attempts[url] = sequence
        try:
            body, final, _ = fetch(url)
            if urllib.parse.urlsplit(final).hostname != "edu.cctv.com":
                raise ValueError("Teaching page redirect left official education host")
            text = body.decode("utf-8", errors="replace")
            match = re.search(r'\bvideotvCodes\s*=\s*["\'](VIDA[A-Za-z0-9]+)["\']', text)
            if match:
                ident = match.group(1)
                albums[ident] = ({"id": ident, "title": title, "url": url},
                                 next((s for s in SUBJECTS if s in title), ""))
        except Exception as error:
            errors.append({"stage": "teaching-page", "type": type(error).__name__})
    checkpoint["catalogAttempts"] = attempts
    return albums, {"teachingLinks": len(links), "attempted": len(selected),
                    "albums": len(albums), "truncated": len(links) > len(selected),
                    "errors": errors}


def _has_more(data, page, page_size, rows):
    if not rows:
        return False
    try:
        total = int(data.get("total", 0))
    except (TypeError, ValueError):
        total = 0
    if total > 0:
        return page * page_size < total
    return len(rows) >= page_size


def _retryable(error):
    if isinstance(error, urllib.error.HTTPError):
        return error.code in (408, 425, 429) or 500 <= error.code < 600
    if isinstance(error, urllib.error.URLError):
        reason = error.reason
        return isinstance(reason, (TimeoutError, OSError)) or "timed out" in str(reason).lower()
    return isinstance(error, (TimeoutError, OSError))


def public_streams(document, ident):
    """Keep explicit public video alternatives; no CDN rewriting or URL guessing."""
    from media import candidates, protected, restricted
    if not isinstance(document, dict) or restricted(document) or protected(document):
        return []
    result = {}
    address = document.get("hls_url")
    if isinstance(address, str):
        parsed = urllib.parse.urlsplit(address)
        if parsed.scheme == "https" and parsed.hostname and not parsed.username and not parsed.password:
            result[address] = {"url": address, "label": "公开教学视频",
                               "resolver": "cctv-public", "resourceId": ident}
    video = document.get("video", {})
    # Multiple chapters are segments, not independent full-lesson alternatives.
    complete = [rows[0] for key, rows in video.items()
                if key.startswith("chapters") and isinstance(rows, list) and len(rows) == 1
                and isinstance(rows[0], dict)] if isinstance(video, dict) else []
    for candidate in candidates(complete):
        parsed = urllib.parse.urlsplit(candidate["url"])
        if (parsed.scheme == "https" and parsed.hostname
                and not parsed.username and not parsed.password):
            result.setdefault(candidate["url"], {**candidate, "label": "公开教学视频"})
    return list(result.values())[:8]


def collect(options, fetch, checkpoint=None):
    report = {"selected": 0, "collected": 0, "lessons": 0, "errors": []}
    checkpoint = checkpoint if checkpoint is not None else {}
    if not isinstance(checkpoint, dict):
        raise ValueError("CCTV discovery state must be an object")

    def read(endpoint, **fields):
        url = endpoint + "?" + urllib.parse.urlencode(fields)
        for attempt in range(3):
            try:
                body, _, _ = fetch(url)
                return json.loads(body)
            except Exception as error:
                if attempt == 2 or not _retryable(error):
                    raise
                time.sleep(0.25 * (attempt + 1))

    albums = {}
    pages = options.get("pages", DEFAULT_PAGES)
    if not isinstance(pages, (list, tuple)):
        raise ValueError("CCTV education pages must be a list")
    pages = list(pages)
    catalog_pages = list(options.get("catalogPages", []))
    report["pageDiscoveryErrors"] = []
    for entry in options.get("discoveryPages", [])[:4]:
        parsed = urllib.parse.urlsplit(entry)
        if parsed.scheme != "https" or parsed.hostname != "edu.cctv.com":
            raise ValueError("CCTV discovery requires an official education page")
        try:
            body, final, _ = fetch(entry)
            parsed_final = urllib.parse.urlsplit(final)
            if parsed_final.scheme != "https" or parsed_final.hostname != "edu.cctv.com":
                raise ValueError("Discovery redirect left official education host")
            text = body.decode("utf-8", errors="replace")
            parser = TeachingLinks()
            parser.feed(text)
            for href in parser.catalogs:
                url = urllib.parse.urljoin(final, href)
                target = urllib.parse.urlsplit(url)
                if (target.scheme == "https" and target.hostname == "edu.cctv.com"
                        and re.fullmatch(r"/ykt/(?:[A-Za-z0-9_-]+/)*index\.shtml", target.path)
                        and not target.query and not target.fragment
                        and url not in catalog_pages and len(catalog_pages) < 16):
                    catalog_pages.append(url)
            for ident in re.findall(r"pagenum=(PAGE[A-Za-z0-9]+)", text):
                if ident not in pages and len(pages) < 40:
                    pages.append(ident)
        except Exception as error:
            report["pageDiscoveryErrors"].append(type(error).__name__)
    report["discoveredPages"] = pages
    report["discoveredCatalogPages"] = catalog_pages
    report["albumPaginationTruncated"] = []
    album_page_limit = max(1, min(int(options.get("albumPages", 10)), 20))
    for page in pages:
        if not re.fullmatch(r"PAGE[A-Za-z0-9]+", page):
            raise ValueError("Invalid CCTV education page")
        for album_page in range(1, album_page_limit + 1):
            try:
                data = read(ALBUMS, id=page, keyword="", p=album_page, topv=2, n=ALBUM_PAGE_SIZE,
                            serviceId="pcedu", t="json")["data"]
                rows = data.get("list", [])
                if not isinstance(rows, list):
                    raise ValueError("CCTV album page requires a list")
            except Exception as error:
                report["errors"].append({"stage": "album-page", "catalog": page,
                                         "page": album_page,
                                         "type": type(error).__name__})
                break
            for album in rows:
                title = album.get("title", "")
                subject = next((s for s in SUBJECTS if s in title), "")
                if (("同上一堂课" in title or title == "少儿美术课堂")
                        and str(album.get("vip_flag", "0")) == "0"):
                    albums[album["id"]] = (album, subject)
            if not _has_more(data, album_page, ALBUM_PAGE_SIZE, rows):
                break
            if album_page == album_page_limit:
                report["albumPaginationTruncated"].append(page)

    advertised, catalog_report = discover_albums(catalog_pages, fetch,
                                                int(options.get("catalogDetails", 48)), checkpoint)
    report["catalogDiscovery"] = catalog_report
    report["errors"].extend(catalog_report["errors"])
    # Existing API metadata is authoritative when the same album is advertised.
    for ident, album in advertised.items():
        albums.setdefault(ident, album)
    requested = options.get("albumIds")
    if requested is not None and (not isinstance(requested, list) or any(
            not isinstance(ident, str) or not re.fullmatch(r"VIDA[A-Za-z0-9]+", ident)
            for ident in requested)):
        raise ValueError("CCTV albumIds must be a list of official album IDs")
    eligible = [item for ident, item in albums.items() if requested is None or ident in requested]
    report["requestedAlbumsNotDiscovered"] = sorted(set(requested or []) - set(albums))
    attempts = checkpoint.get("albumAttempts", {})
    if not isinstance(attempts, dict):
        attempts = {}
    attempts = {ident: value for ident, value in attempts.items()
                if ident in albums and isinstance(value, int) and not isinstance(value, bool)}
    eligible.sort(key=lambda item: (attempts.get(item[0]["id"], 0), item[0]["id"]))
    selected = eligible[:max(1, min(int(options.get("maxAlbums", 64)), 256))]
    sequence = max(attempts.values(), default=0)
    for album, _ in selected:
        sequence += 1
        attempts[album["id"]] = sequence
    checkpoint["albumAttempts"] = attempts
    report["discoveredAlbums"] = len(albums)
    report["albumLimitTruncated"] = len(selected) < len(eligible)
    report["selected"] = len(selected)
    report["selectedAlbumIds"] = [album["id"] for album, _ in selected]
    cursors = checkpoint.get("lessonNextPages", {})
    if not isinstance(cursors, dict):
        cursors = {}
    cursors = {ident: page for ident, page in cursors.items()
               if isinstance(ident, str) and re.fullmatch(r"VIDA[A-Za-z0-9]+", ident)
               and isinstance(page, int) and not isinstance(page, bool)
               and page > 0}

    def album_courses(item):
        album, subject = item
        if not re.fullmatch(r"VIDA[A-Za-z0-9]+", album["id"]):
            raise ValueError("Invalid CCTV education album")
        groups, seen, truncated, errors = {}, set(), False, []
        lesson_page_limit = max(1, min(int(options.get("lessonPages", 10)), 10))
        start = cursors.get(album["id"], 1)
        next_page = start
        for page in range(start, start + lesson_page_limit):
            try:
                data = read(LESSONS, id=album["id"], serviceId="pcedu", p=page,
                            n=LESSON_PAGE_SIZE)["data"]
                rows = data.get("list", [])
                if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                    raise ValueError("CCTV lesson page requires a list of objects")
            except Exception as error:
                errors.append({"stage": "lesson-page", "catalog": album["id"],
                               "page": page, "type": type(error).__name__})
                next_page, truncated = page, True
                break
            for position, row in enumerate(rows):
                if str(row.get("vip_flag", "0")) != "0":
                    continue
                title = row.get("title", "")
                guid = row.get("guid", "")
                if not title or not re.fullmatch(r"[a-fA-F0-9]{32}", guid):
                    continue
                lesson_subject = subject or next((s for s in SUBJECTS if s in title), "")
                if not lesson_subject:
                    continue
                if guid in seen:
                    continue
                seen.add(guid)
                from classification import title_grade
                grade = title_grade(title) or next(
                    (stage for stage in ("小学", "初中", "高中") if stage in title), "未标注年级")
                term_match = re.search(r"(?:年级|高[一二三])\s*([上下])", title)
                term = term_match.group(1) + "学期" if term_match else "未标注册次"
                from classification import title_volume
                volume = title_volume(title)
                edition = title_edition(title)
                if volume:
                    term = volume
                key = grade + "-" + term
                # Mixed-subject albums need independent groups without changing existing IDs.
                if not subject:
                    key += "-" + lesson_subject
                if edition != "未标注版本":
                    key += "-" + edition
                if key not in groups:
                    groups[key] = {
                        "id": "cctv-" + album["id"] + "-" + key,
                        "title": album["title"] + " · " + grade + " · " + term
                                 + (" · " + lesson_subject if not subject else ""),
                        "province": "全国通用教材", "city": "", "district": "",
                        "schoolYear": "未标注学年", "grade": grade, "subject": lesson_subject,
                        "edition": edition, "term": term,
                        "volume": volume, "classificationEvidence": title,
                        "cover": album.get("image", ""), "source": "央视网同上一堂课",
                        "sourceUrl": album.get("url", ""),
                        "scope": "历史公开教学专题，非当地教材采用证明", "lessons": [],
                    }
                lesson = {"id": guid, "title": title, "unit": "同上一堂课",
                          "sourceUrl": row.get("url", ""), "candidates": [],
                          "lessonOrder": (page - 1) * LESSON_PAGE_SIZE + position,
                          "publishedAt": row.get("time", "")}
                try:
                    media = read(VIDEO, pid=guid)
                    lesson["candidates"] = public_streams(media, guid)
                except Exception as error:
                    lesson["discoveryErrors"] = [str(error)]
                groups[key]["lessons"].append(lesson)
            if not _has_more(data, page, LESSON_PAGE_SIZE, rows):
                next_page = 1
                break
            next_page = page + 1
            if page == start + lesson_page_limit - 1:
                truncated = True
        if start > 1 or truncated:
            for course in groups.values():
                course["collectionIncomplete"] = True
        return list(groups.values()), truncated, next_page, errors, start

    courses = []
    report["lessonPaginationTruncated"] = []
    report["lessonPagination"] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        for album, future in zip(selected, [pool.submit(album_courses, item) for item in selected]):
            try:
                found, truncated, next_page, errors, start = future.result()
                cursors[album[0]["id"]] = next_page
                report["errors"].extend(errors)
                report["lessonPagination"].append(
                    {"catalog": album[0]["id"], "startPage": start, "nextPage": next_page})
                if truncated:
                    report["lessonPaginationTruncated"].append(album[0]["id"])
                courses.extend(found)
                report["collected"] += 1
                report["lessons"] += sum(len(c["lessons"]) for c in found)
            except Exception as error:
                report["errors"].append({"catalog": album[0]["id"], "error": str(error)})
    checkpoint["lessonNextPages"] = cursors
    return courses, report
