"""Read public CCTV teaching lessons through the education website's APIs."""
import concurrent.futures
import json
import re
import time
import urllib.error
import urllib.parse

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

    selected = list(albums.values())[:max(1, min(int(options.get("maxAlbums", 64)), 64))]
    report["selected"] = len(selected)

    def album_courses(item):
        album, subject = item
        if not re.fullmatch(r"VIDA[A-Za-z0-9]+", album["id"]):
            raise ValueError("Invalid CCTV education album")
        groups, seen = {}, set()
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
        return list(groups.values())

    courses = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        for album, future in zip(selected, [pool.submit(album_courses, item) for item in selected]):
            try:
                found = future.result()
                courses.extend(found)
                report["collected"] += 1
                report["lessons"] += sum(len(c["lessons"]) for c in found)
            except Exception as error:
                report["errors"].append({"catalog": album[0]["id"], "error": str(error)})
    return courses, report
