"""Read public CCTV teaching lessons through the education website's APIs."""
import concurrent.futures
import json
import re
import urllib.parse

ALBUMS = "https://api.cntv.cn/newVideoset/getVideoAlbumListByPrimaryPageId"
LESSONS = "https://api.cntv.cn/NewVideo/getVideoListByAlbumIdNew"
VIDEO = "https://vdn.apps.cntv.cn/api/getHttpVideoInfo.do"
DEFAULT_PAGE = "PAGEfpnjs3ulee3yz9opTCq7201126"
SUBJECTS = ("语文", "数学", "英语", "物理", "化学", "生物", "历史", "地理", "政治")


def collect(options, fetch):
    report = {"selected": 0, "collected": 0, "lessons": 0, "errors": []}

    def read(endpoint, **fields):
        body, _, _ = fetch(endpoint + "?" + urllib.parse.urlencode(fields))
        return json.loads(body)

    albums = {}
    for page in options.get("pages", [DEFAULT_PAGE]):
        if not re.fullmatch(r"PAGE[A-Za-z0-9]+", page):
            raise ValueError("Invalid CCTV education page")
        data = read(ALBUMS, id=page, keyword="", p=1, topv=2, n=50,
                    serviceId="pcedu", t="json")["data"]
        for album in data.get("list", []):
            title = album.get("title", "")
            subject = next((s for s in SUBJECTS if s in title), "")
            if "同上一堂课" in title and subject and str(album.get("vip_flag", "0")) == "0":
                albums[album["id"]] = (album, subject)

    selected = list(albums.values())[:max(1, min(int(options.get("maxAlbums", 8)), 32))]
    report["selected"] = len(selected)

    def album_courses(item):
        album, subject = item
        if not re.fullmatch(r"VIDA[A-Za-z0-9]+", album["id"]):
            raise ValueError("Invalid CCTV education album")
        groups = {}
        for page in range(1, max(1, min(int(options.get("lessonPages", 2)), 10)) + 1):
            data = read(LESSONS, id=album["id"], serviceId="pcedu", p=page, n=20)["data"]
            rows = data.get("list", [])
            for row in rows:
                if str(row.get("vip_flag", "0")) != "0":
                    continue
                title = row.get("title", "")
                guid = row.get("guid", "")
                if not title or not re.fullmatch(r"[a-fA-F0-9]{32}", guid):
                    continue
                grade_match = re.search(r"([一二三四五六七八九十]+年级|高[一二三])", title)
                grade = grade_match.group(1) if grade_match else next(
                    (stage for stage in ("小学", "初中", "高中") if stage in title), "未标注年级")
                term_match = re.search(r"(?:年级|高[一二三])\s*([上下])", title)
                term = term_match.group(1) + "学期" if term_match else "未标注册次"
                key = grade + "-" + term
                if key not in groups:
                    groups[key] = {
                        "id": "cctv-" + album["id"] + "-" + key,
                        "title": album["title"] + " · " + grade + " · " + term,
                        "province": "全国通用教材", "city": "", "district": "",
                        "schoolYear": "未标注学年", "grade": grade, "subject": subject,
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
            if not rows or page * 20 >= int(data.get("total", 0)):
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
