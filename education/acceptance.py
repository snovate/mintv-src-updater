"""Bounded public HLS acceptance, separate from publication and Android playback."""
import argparse
import datetime as dt
import json
import re
import time
import urllib.parse
from pathlib import Path

from classification import GRADES, applicable_grades
from update import atomic, decode_sample, fetch, now, public_error


def resolve(media, download=fetch):
    """Match the Android public resolver; never guess or rewrite a CDN address."""
    resolver = media.get("resolver", "")
    if not resolver:
        return media
    ident = media.get("resourceId", "")
    if resolver != "cctv-public" or not re.fullmatch(r"[a-fA-F0-9]{32}", ident):
        raise ValueError("Unsupported public resolver or invalid resource ID")
    endpoint = "https://vdn.apps.cntv.cn/api/getHttpVideoInfo.do?pid=" + ident
    body, final, _ = download(endpoint, 512 * 1024, {})
    parsed = urllib.parse.urlsplit(final)
    if parsed.scheme != "https" or parsed.hostname != "vdn.apps.cntv.cn":
        raise ValueError("Public resolver redirect left official host")
    data = json.loads(body)
    from media import protected, restricted
    if protected(data) or restricted(data):
        raise ValueError("Public resolver reports restricted media")
    address = data.get("hls_url", "")
    if not isinstance(address, str):
        raise ValueError("Public resolver returned invalid media")
    target = urllib.parse.urlsplit(address)
    if (target.scheme != "https" or not target.hostname or target.username
            or target.password or "/" + ident + "/" not in target.path):
        raise ValueError("Public resolver returned no matching HTTPS media")
    return {**media, "url": address}


def segments(text, base):
    if "#EXT-X-ENDLIST" not in text:
        raise ValueError("Finite VOD playlist required for tail acceptance")
    if any(line.startswith("#EXT-X-KEY:") and "METHOD=NONE" not in line
           for line in text.splitlines()):
        raise ValueError("Encrypted playlists excluded from public acceptance")
    if "#EXT-X-BYTERANGE" in text or "#EXT-X-MAP" in text:
        raise ValueError("Byte-range/fMP4 acceptance not implemented")
    rows, duration = [], None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("#EXTINF:"):
            duration = float(line.partition(":")[2].split(",")[0])
            if not 0 < duration <= 120:
                raise ValueError("Invalid segment duration")
        elif line and not line.startswith("#"):
            if duration is None:
                raise ValueError("Segment without duration")
            rows.append((urllib.parse.urljoin(base, line), duration))
            duration = None
    if not rows:
        raise ValueError("No media segments")
    return rows


def inspect(media, download=fetch, decode=decode_sample):
    """Decode bounded consecutive opening segments and seek samples; not full playback."""
    media = resolve(media, download)
    headers = media.get("headers", {})
    url = media["url"]
    for _ in range(4):
        body, final, _ = download(url, 2 * 1024 * 1024, headers)
        text = body.decode("utf-8-sig")
        if not text.lstrip().startswith("#EXTM3U"):
            raise ValueError("HLS playlist required")
        if "#EXT-X-STREAM-INF:" not in text:
            break
        lines = [line.strip() for line in text.splitlines()
                 if line.strip() and not line.strip().startswith("#")]
        if not lines:
            raise ValueError("Empty master playlist")
        url = urllib.parse.urljoin(final, lines[0])
    else:
        raise ValueError("HLS nesting exceeds limit")
    rows = segments(text, final)
    opening, seconds = [], 0
    for index, (_, duration) in enumerate(rows[:8]):
        opening.append(index)
        seconds += duration
        if seconds >= 20:
            break
    if seconds < 20 and len(opening) < len(rows):
        raise ValueError("Opening sample budget insufficient for twenty-second target")
    groups = {"opening": opening, "middle": [len(rows) // 2], "tail": [len(rows) - 1]}
    cache, results = {}, {}
    for name, indices in groups.items():
        for index in indices:
            if index not in cache:
                data, _, _ = download(rows[index][0], 4 * 1024 * 1024, headers)
                cache[index] = decode(data)
        results[name] = {"segments": len(indices),
                         "durationSeconds": sum(rows[index][1] for index in indices)}
    return {"verification": "bounded-opening-middle-tail",
            "resolution": media.get("resolver") or "published-address",
            "openingTargetReached": seconds >= 20 or len(opening) == len(rows),
            "durationSeconds": sum(duration for _, duration in rows), "samples": results,
            "scope": "Segment decode only; not Android playback or complete-course acceptance"}


def run(index_path, report_path, per_grade=1):
    index = json.loads(index_path.read_text(encoding="utf-8-sig"))
    report = {"checkedAt": now().isoformat(), "grades": {}, "scope":
              "Bounded HLS samples; absent grades remain missing; no coverage inference"}
    tested = {}
    for grade in GRADES:
        courses = [course for course in index["courses"]
                   if grade in applicable_grades(course) and course.get("playableCount", 0) > 0
                   and course.get("subject") in ("数学", "物理", "化学")]
        attempts = []
        for course in courses:
            relative = Path(course["lessonsUrl"])
            root = index_path.parent.resolve()
            target = (root / relative).resolve()
            if not target.is_relative_to(root):
                raise ValueError("Lesson document must remain inside catalog directory")
            document = json.loads(target.read_text(encoding="utf-8-sig"))
            for lesson in document.get("lessons", []):
                if len(attempts) >= per_grade:
                    break
                media = next(iter(lesson.get("media", [])), None)
                if media is None:
                    continue
                identity = (course["id"], lesson["id"])
                if identity not in tested:
                    started = time.monotonic()
                    item = {"course": course["id"], "lesson": lesson["id"]}
                    try:
                        deadline = dt.datetime.fromisoformat(
                            media.get("validUntil", "").replace("Z", "+00:00"))
                        if deadline.tzinfo is None or deadline <= now():
                            raise ValueError("Published media verification has expired")
                        item.update(status="passed", result=inspect(media))
                    except Exception as error:
                        item.update(status="failed", reason=public_error(error))
                    item["elapsedMs"] = int((time.monotonic() - started) * 1000)
                    tested[identity] = item
                attempts.append(tested[identity])
            if len(attempts) >= per_grade:
                break
        report["grades"][grade] = {"status": "missing" if not attempts else
                                  "passed" if all(a["status"] == "passed" for a in attempts) else "failed",
                                  "attempts": attempts}
        atomic(report_path, report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--per-grade", type=int, default=1)
    args = parser.parse_args()
    if not 1 <= args.per_grade <= 5:
        parser.error("--per-grade must be between 1 and 5")
    report = run(args.index, args.report, args.per_grade)
    print(json.dumps({grade: row["status"] for grade, row in report["grades"].items()},
                     ensure_ascii=False))
    return 0 if all(row["status"] == "passed" for row in report["grades"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
