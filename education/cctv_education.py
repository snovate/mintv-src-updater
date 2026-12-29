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


class TeachingLinks(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows, self.href, self.text = [], None, []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.href = dict(attrs).get("href")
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


def discover_albums(entries, fetch, max_details=48):
    """Follow only explicitly labelled official teaching pages, not general videos."""
    albums, links, errors = {}, {}, []
    for entry in entries[:4]:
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
    selected = list(links.items())[:max(0, min(100, max_details))]
    for url, title in selected:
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


def collect(options, fetch):
    report = {"selected": 0, "collected": 0, "lessons": 0, "errors": []}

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
    report["pageDiscoveryErrors"] = []
    for entry in options.get("discoveryPages", [])[:4]:
        parsed = urllib.parse.urlsplit(entry)
        if parsed.scheme != "https" or parsed.hostname != "edu.cctv.com":
            raise ValueError("CCTV discovery requires an official education page")
        try:
            body, _, _ = fetch(entry)
            for ident in re.findall(r"pagenum=(PAGE[A-Za-z0-9]+)", body.decode("utf-8", errors="replace")):
                if ident not in pages and len(pages) < 40:
                    pages.append(ident)
        except Exception as error:
            report["pageDiscoveryErrors"].append(type(error).__name__)
    report["discoveredPages"] = pages
    report["albumPaginationTruncated"] = []
    album_page_limit = max(1, min(int(options.get("albumPages", 10)), 20))
    for page in pages:
        if not re.fullmatch(r"PAGE[A-Za-z0-9]+", page):
            raise ValueError("Invalid CCTV education page")
        for album_page in range(1, album_page_limit + 1):
            data = read(ALBUMS, id=page, keyword="", p=album_page, topv=2, n=ALBUM_PAGE_SIZE,
                        serviceId="pcedu", t="json")["data"]
            rows = data.get("list", [])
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

    advertised, catalog_report = discover_albums(options.get("catalogPages", []), fetch,
                                                int(options.get("catalogDetails", 48)))
    report["catalogDiscovery"] = catalog_report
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
    selected = eligible[:max(1, min(int(options.get("maxAlbums", 64)), 256))]
    report["discoveredAlbums"] = len(albums)
    report["albumLimitTruncated"] = len(selected) < len(eligible)
    report["selected"] = len(selected)

    def album_courses(item):
        album, subject = item
        if not re.fullmatch(r"VIDA[A-Za-z0-9]+", album["id"]):
            raise ValueError("Invalid CCTV education album")
        groups, seen, truncated = {}, set(), False
        lesson_page_limit = max(1, min(int(options.get("lessonPages", 10)), 10))
        for page in range(1, lesson_page_limit + 1):
            data = read(LESSONS, id=album["id"], serviceId="pcedu", p=page,
                        n=LESSON_PAGE_SIZE)["data"]
            rows = data.get("list", [])
            for row in rows:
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
                grade_match = re.search(r"([一二三四五六七八九十]+年级|高[一二三])", title)
                grade = grade_match.group(1) if grade_match else next(
                    (stage for stage in ("小学", "初中", "高中") if stage in title), "未标注年级")
                term_match = re.search(r"(?:年级|高[一二三])\s*([上下])", title)
                term = term_match.group(1) + "学期" if term_match else "未标注册次"
                from classification import title_volume
                volume = title_volume(title)
                if volume:
                    term = volume
                key = grade + "-" + term
                # Mixed-subject albums need independent groups without changing existing IDs.
                if not subject:
                    key += "-" + lesson_subject
                if key not in groups:
                    groups[key] = {
                        "id": "cctv-" + album["id"] + "-" + key,
                        "title": album["title"] + " · " + grade + " · " + term
                                 + (" · " + lesson_subject if not subject else ""),
                        "province": "全国通用教材", "city": "", "district": "",
                        "schoolYear": "未标注学年", "grade": grade, "subject": lesson_subject,
                        "edition": "未标注版本", "term": term,
                        "volume": volume, "classificationEvidence": title,
                        "cover": album.get("image", ""), "source": "央视网同上一堂课",
                        "sourceUrl": album.get("url", ""),
                        "scope": "历史公开教学专题，非当地教材采用证明", "lessons": [],
                    }
                lesson = {"id": guid, "title": title, "unit": "同上一堂课",
                          "sourceUrl": row.get("url", ""), "candidates": [],
                          "publishedAt": row.get("time", "")}
                try:
                    media = read(VIDEO, pid=guid)
                    url = media.get("hls_url")
                    if isinstance(url, str) and urllib.parse.urlsplit(url).scheme == "https":
                        lesson["candidates"].append({"url": url, "label": "公开教学视频",
                                                     "resolver": "cctv-public", "resourceId": guid})
                except Exception as error:
                    lesson["discoveryErrors"] = [str(error)]
                groups[key]["lessons"].append(lesson)
            if not _has_more(data, page, LESSON_PAGE_SIZE, rows):
                break
            if page == lesson_page_limit:
                truncated = True
        return list(groups.values()), truncated

    courses = []
    report["lessonPaginationTruncated"] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        for album, future in zip(selected, [pool.submit(album_courses, item) for item in selected]):
            try:
                found, truncated = future.result()
                if truncated:
                    report["lessonPaginationTruncated"].append(album[0]["id"])
                courses.extend(found)
                report["collected"] += 1
                report["lessons"] += sum(len(c["lessons"]) for c in found)
            except Exception as error:
                report["errors"].append({"catalog": album[0]["id"], "error": str(error)})
    return courses, report
