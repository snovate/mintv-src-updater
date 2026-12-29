"""Independent education catalog publisher. No imports from the VOD/live pipeline."""
import argparse
import concurrent.futures
import datetime as dt
import hashlib
import ipaddress
import json
import os
import re
from contextlib import contextmanager
from pathlib import Path
import socket
import shutil
import subprocess
import threading
import time
import urllib.parse
import urllib.request

MAX_BYTES = 8 * 1024 * 1024
REJECTION_LOCK = threading.Lock()


def verified_candidate(candidate, rejected, revision=""):
    from media import protected, restricted
    if protected(candidate):
        raise ValueError("Protected media requires supported authorized playback")
    if restricted(candidate):
        raise ValueError("HTTP 401: media requires authorization")
    identity = json.dumps([revision, candidate], sort_keys=True)
    key = hashlib.sha256(identity.encode()).hexdigest()
    with REJECTION_LOCK:
        entry = rejected.get(key, {})
    if entry.get("until", 0) > time.time():
        raise ValueError(entry["reason"])
    try:
        result = probe(candidate)
        with REJECTION_LOCK:
            rejected.pop(key, None)
        return result
    except Exception as error:
        code = failure_code([str(error)], 1)
        if code in ("access-restricted", "protected-media"):
            with REJECTION_LOCK:
                rejected[key] = {"until": time.time() + 86400, "reason":
                                 "Protected media requires supported authorized playback"
                                 if code == "protected-media" else "HTTP 403: media access restricted"}
        raise


@contextmanager
def publisher_lock(output):
    output.mkdir(parents=True, exist_ok=True)
    lock = output / ".publish.lock"
    stream = lock.open("a+b")
    try:
        if os.name == "nt":
            import msvcrt
            stream.seek(0)
            if not stream.read(1):
                stream.write(b"0")
                stream.flush()
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        stream.close()


def now():
    return dt.datetime.now(dt.timezone.utc)


def _media_is_fresh(media, margin_minutes=5):
    try:
        valid_until = dt.datetime.fromisoformat(
            str(media["validUntil"]).replace("Z", "+00:00"))
        if valid_until.tzinfo is None:
            valid_until = valid_until.replace(tzinfo=dt.timezone.utc)
        return (media.get("verification") == "bounded-video-frame"
                and valid_until > now() + dt.timedelta(minutes=margin_minutes))
    except (KeyError, TypeError, ValueError):
        return False


def validate_url(url):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("https", "http") or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Public HTTP(S) URL required")
    addresses = socket.getaddrinfo(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise ValueError("Non-public destination")
    return url


class Redirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url, limit=MAX_BYTES, headers=None, partial=False):
    validate_url(url)
    fields = {"User-Agent": "MinTV-Education/1.0"}
    fields.update(headers or {})
    if partial:
        fields["Range"] = f"bytes=0-{limit - 1}"
    request = urllib.request.Request(url, headers=fields)
    started = time.monotonic()
    with urllib.request.build_opener(Redirect()).open(request, timeout=6) as response:
        body = response.read(limit if partial else limit + 1)
        if len(body) > limit:
            raise ValueError("Response too large")
        return body, response.geturl(), int((time.monotonic() - started) * 1000)


def video_sample(url, headers, depth=0):
    if depth > 3:
        raise ValueError("HLS nesting exceeds limit")
    body, final, latency = fetch(url, 2 * 1024 * 1024, headers, True)
    if not body.lstrip().startswith(b"#EXTM3U"):
        return body, latency
    text = body.decode("utf-8-sig")
    if any(line.startswith("#EXT-X-KEY:") and "METHOD=NONE" not in line for line in text.splitlines()):
        raise ValueError("Encrypted media requires authorized playback support")
    lines = [line.strip() for line in text.splitlines() if line.strip() and not line.strip().startswith("#")]
    if not lines:
        raise ValueError("Empty HLS playlist")
    body, elapsed = video_sample(urllib.parse.urljoin(final, lines[0]), headers, depth + 1)
    latency += elapsed
    import re
    initialization = re.search(r'#EXT-X-MAP:[^\r\n]*URI="([^"]+)"', text)
    if initialization:
        prefix, _, elapsed = fetch(urllib.parse.urljoin(final, initialization.group(1)), 262144, headers, True)
        body = prefix + body
        latency += elapsed
    return body, latency


def decode_sample(body):
    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        raise ValueError("ffmpeg and ffprobe are required for verified video publication")
    fields = subprocess.run([ffprobe, "-v", "error", "-protocol_whitelist", "pipe",
                             "-select_streams", "v:0", "-show_entries", "stream=codec_name,width,height",
                             "-of", "json", "pipe:0"], input=body, capture_output=True, timeout=8, check=True)
    streams = json.loads(fields.stdout).get("streams", [])
    if not streams or not streams[0].get("width") or not streams[0].get("height"):
        raise ValueError("No video stream in media sample")
    decoded = subprocess.run([ffmpeg, "-v", "error", "-protocol_whitelist", "pipe", "-i", "pipe:0",
                              "-map", "0:v:0", "-frames:v", "1", "-f", "image2pipe", "-c:v", "mjpeg", "pipe:1"],
                             input=body, capture_output=True, timeout=8)
    if not decoded.stdout.startswith(b"\xff\xd8"):
        raise ValueError("Video frame decode failed")
    return streams[0]


def probe(candidate):
    """Bounded video sample decode; not a sustained playback guarantee."""
    url = candidate["url"]
    headers = candidate.get("headers", {})
    if not isinstance(headers, dict) or any(
            k.lower() not in ("user-agent", "referer", "origin", "accept")
            or not isinstance(v, str) or "\r" in v or "\n" in v for k, v in headers.items()):
        raise ValueError("Unsupported public media header")
    body, latency = video_sample(url, headers)
    if not (b"ftyp" in body[:64] or body[:1] == b"\x47" or body.startswith(b"\x1a\x45\xdf\xa3")):
        raise ValueError("Not recognized video media; HTML pages are not playback URLs")
    properties = decode_sample(body)
    valid_until = now() + dt.timedelta(hours=12)
    if candidate.get("expiresAt"):
        valid_until = min(valid_until, dt.datetime.fromisoformat(candidate["expiresAt"].replace("Z", "+00:00")))
    if valid_until <= now() + dt.timedelta(minutes=5):
        raise ValueError("Media expires too soon")
    result = {"url": url, "label": candidate.get("label", ""), "headers": headers,
            "latencyMs": latency, "checkedAt": now().isoformat(), "validUntil": valid_until.isoformat(),
            "width": properties["width"], "height": properties["height"], "codec": properties.get("codec_name", ""),
            "verification": "bounded-video-frame", "validityBasis": "probe-freshness-upper-bound"}
    if candidate.get("resolver") == "cctv-public":
        if not re.fullmatch(r"[a-fA-F0-9]{32}", candidate.get("resourceId", "")):
            raise ValueError("Invalid public education resource id")
        result.update(resolver="cctv-public", resourceId=candidate["resourceId"])
    return result


def failure_code(errors, candidate_count):
    text = " ".join(errors).lower()
    if "protected media" in text or "encrypted media" in text:
        return "protected-media"
    if "deferred by request budget" in text:
        return "detail-pending"
    if re.search(r"\b(?:401|403)\b", text):
        return "access-restricted"
    if "timed out" in text or "timeout" in text:
        return "probe-timeout" if candidate_count else "detail-timeout"
    if not candidate_count:
        return "no-public-media"
    return "probe-inconclusive"


def public_error(error):
    # Diagnostics describe failures without publishing signed URL query strings.
    return re.sub(r"https?://[^\s'\"<>]+", "[media URL]", str(error))[:512]


def refresh_due(checkpoint, output):
    """Revisit previously successful courses before their published probes expire."""
    index = output / "education.json"
    if not index.exists():
        return
    for course in json.loads(index.read_text(encoding="utf-8")).get("courses", []):
        if not course.get("id", "").startswith("smartedu:") or not course.get("playableCount"):
            continue
        try:
            document = json.loads((output / course["lessonsUrl"]).read_text(encoding="utf-8"))
            deadlines = [dt.datetime.fromisoformat(media["validUntil"].replace("Z", "+00:00"))
                         for lesson in document["lessons"] for media in lesson.get("media", [])]
            if deadlines and min(deadlines) > now() + dt.timedelta(hours=3):
                continue
        except (OSError, KeyError, ValueError, TypeError):
            pass
        ident = course["id"].removeprefix("smartedu:")
        checkpoint.pop(ident, None)
        checkpoint.setdefault("_attempts", {})[ident] = -1


def atomic(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    try:
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def build_directory(courses, output, generated_at):
    """Build a browseable region-to-unit tree beside the flat client index."""
    root = {}

    def node(parent, name):
        return parent.setdefault(name or "未标注", {"name": name or "未标注", "children": {}, "courses": []})

    for course in courses:
        cursor = root
        for field in ("province", "city", "district", "schoolYear", "grade", "subject", "edition", "term"):
            current = node(cursor, course.get(field, ""))
            cursor = current["children"]
        course_node = node(cursor, course.get("title", "未命名课程"))
        course_node["courses"].append({
            "id": course["id"],
            "title": course["title"],
            "lessonsUrl": course["lessonsUrl"],
            "lessonCount": course["lessonCount"],
            "playableCount": course["playableCount"],
        })
        try:
            lessons = json.loads((output / course["lessonsUrl"]).read_text(encoding="utf-8")).get("lessons", [])
        except (OSError, ValueError, TypeError):
            lessons = []
        for lesson in lessons:
            unit = node(course_node["children"], lesson.get("unit", "未标注单元"))
            unit.setdefault("lessons", []).append({
                "id": lesson.get("id", ""),
                "title": lesson.get("title", ""),
                "status": lesson.get("status", "unavailable"),
            })

    def flatten(values):
        result = []
        for value in values.values():
            children = flatten(value["children"])
            row = {"name": value["name"]}
            if value["courses"]:
                row["courses"] = value["courses"]
            if value.get("lessons"):
                row["lessons"] = value["lessons"]
            if children:
                row["children"] = children
            result.append(row)
        return result

    return {
        "kind": "education-directory",
        "generatedAt": generated_at,
        "levels": ["province", "city", "district", "schoolYear", "grade", "subject", "edition", "term", "course", "unit"],
        "groups": flatten(root),
    }


def apply_assignments(courses, framework):
    """Attach reviewed documentary assignments without relabeling national catalogs."""
    records = json.loads(Path(__file__).with_name("assignments.json").read_text(encoding="utf-8"))
    identities = {course["id"]: course for course in courses}
    for course in courses:
        course["applicability"] = []
    for assignment in records["assignments"]:
        if not all(isinstance(assignment.get(key), str) and assignment[key].strip()
                   for key in ("courseId", "province", "evidenceUrl", "evidenceNote")):
            raise ValueError("Textbook assignment evidence is incomplete")
        parsed = urllib.parse.urlsplit(assignment["evidenceUrl"])
        if parsed.scheme != "https" or not parsed.hostname:
            raise ValueError("Textbook assignment evidence URL must be HTTPS")
        parent = ""
        if assignment.get("district") and not assignment.get("city"):
            raise ValueError("District assignment requires a city")
        for field in ("province", "city", "district"):
            name = assignment.get(field, "")
            if not name:
                break
            row = next((r for r in framework["regions"] if r["parent"] == parent and r["name"] == name), None)
            if row is None:
                raise ValueError("Unknown textbook assignment region")
            parent = row["code"]
        if assignment.get("schoolYear") and not assignment.get("yearEvidence"):
            raise ValueError("Textbook assignment academic year needs evidence")
        if assignment["courseId"] in identities:
            identities[assignment["courseId"]]["applicability"].append(assignment)
    return records


def publish(config, output):
    with publisher_lock(output):
        return publish_locked(config, output)


def publish_locked(config, output):
    courses, failures = [], []
    index = output / "education.json"
    staged = output / "catalog-state.json"
    accumulated = json.loads(staged.read_text(encoding="utf-8")) if staged.exists() else {}
    old = json.loads(index.read_text(encoding="utf-8")) if index.exists() else {}
    existing = {**accumulated, **{c["id"]: c for c in old.get("courses", [])}}

    def previous_lessons(course_id):
        row = existing.get(course_id) or {}
        filename = row.get("lessonsUrl", "")
        if not isinstance(filename, str) or not filename.startswith("lessons/"):
            return {}
        try:
            document = json.loads((output / filename).read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return {}
        return {lesson.get("id"): lesson for lesson in document.get("lessons", [])
                if isinstance(lesson, dict) and lesson.get("id")}
    rejection_path = output / "rejected-media.json"
    rejected = json.loads(rejection_path.read_text(encoding="utf-8")) if rejection_path.exists() else {}
    rejected = {key: entry for key, entry in rejected.items() if entry.get("until", 0) > time.time()}
    discovery = {}
    inputs = list(config.get("courses", []))
    if config.get("cctvEducation", {}).get("enabled"):
        from cctv_education import collect as collect_public_lessons
        try:
            found, report = collect_public_lessons(config["cctvEducation"], fetch)
            inputs.extend(found)
            discovery["cctvEducation"] = report
            failures.extend(report["errors"])
        except Exception as error:
            failures.append({"catalog": "cctvEducation", "error": str(error)})
    checkpoint = None
    if config.get("smartedu", {}).get("enabled"):
        from smartedu import collect
        try:
            state_path = output / "discovery-state.json"
            checkpoint = (json.loads(state_path.read_text(encoding="utf-8"))
                          if state_path.exists() and (output / "catalog-state.json").exists() else {})
            refresh_due(checkpoint, output)
            audit_path = output / "coverage-audit.json"
            try:
                prior_coverage = json.loads(audit_path.read_text(encoding="utf-8")) if audit_path.exists() else {}
            except (OSError, ValueError):
                prior_coverage = {}
            found, smartedu_report = collect(config["smartedu"], fetch, checkpoint, prior_coverage)
            discovery.update(smartedu_report)
            inputs.extend(found)
            failures.extend(discovery["errors"])
        except Exception as error:
            failures.append({"catalog": "smartedu", "error": str(error)})
    for url in config.get("catalogs", []):
        try:
            body, _, _ = fetch(url)
            catalog = json.loads(body)
            inputs.extend(catalog["courses"])
        except Exception as error:
            failures.append({"catalog": url, "error": str(error)})
    from discovery import collect as discover
    try:
        found, discovery_report = discover(config.get("publicDiscovery", {}), fetch)
    except Exception as error:
        found, discovery_report = [], {"sources": [], "error": public_error(error)}
        failures.append({"catalog": "publicDiscovery", "error": public_error(error)})
    inputs.extend(found)
    atomic(output / "source-discovery.json", discovery_report)
    from classification import normalize
    identities = set()
    for course in inputs:
        try:
            course = normalize(course)
            if not all(isinstance(course.get(k), str) and course[k].strip() for k in ("id", "title", "grade", "subject", "edition", "term")):
                raise ValueError("Required course metadata missing")
            if course["id"] in identities:
                raise ValueError("Duplicate course id")
            identities.add(course["id"])
            # Never infer a school year or a district textbook assignment from fetch time.
            if (course.get("province") not in (None, "", "全国通用教材") or course.get("city") or course.get("district")) and not course.get("mappingEvidence"):
                raise ValueError("Regional assignment needs evidence")
            if course.get("schoolYear") not in (None, "", "未标注学年") and not course.get("yearEvidence"):
                raise ValueError("Academic year needs evidence")
            if course.get("discoveryOnly") and course["id"] in existing:
                # Metadata enumeration must not erase previously resolved lesson documents.
                courses.append(existing[course["id"]])
                continue
            lessons = course.get("lessons", [])
            if course.get("lessonsSource"):
                body, _, _ = fetch(course["lessonsSource"])
                lessons = json.loads(body)["lessons"]
            old_lessons = previous_lessons(course["id"])
            def normalize_lesson(item):
                position, lesson = item
                if not lesson.get("id") or not lesson.get("title"):
                    raise ValueError("Lesson id/title missing")
                media, errors = [], [public_error(error) for error in lesson.get("discoveryErrors") or []]
                candidates = list({c["url"]: c for c in lesson.get("candidates", [])[:8]}.values())
                for candidate in candidates:
                    from media import protected, restricted
                    old = old_lessons.get(lesson["id"], {})
                    reusable = next((media for media in old.get("media", [])
                                     if media.get("url") == candidate.get("url")
                                     and not protected(candidate) and not restricted(candidate)
                                     and media.get("headers", {}) == candidate.get("headers", {})
                                     and media.get("resolver", "") == candidate.get("resolver", "")
                                     and media.get("resourceId", "") == candidate.get("resourceId", "")
                                     and not candidate.get("expiresAt")
                                     and _media_is_fresh(media)), None)
                    if reusable is not None:
                        media.append(reusable)
                        continue
                    try:
                        media.append(verified_candidate(candidate, rejected, course.get("sourceRevision", "")))
                    except Exception as error:
                        errors.append(public_error(error))
                media.sort(key=lambda m: (m["latencyMs"], m.get("width", 0) * m.get("height", 0) * -1))
                return {"id": lesson["id"], "title": lesson["title"], "unit": lesson.get("unit", ""),
                                   "chapterIds": lesson.get("chapterIds", []),
                                   "media": media, "status": "available" if media else "unavailable",
                                   "unitOrder": lesson.get("unitOrder", 0),
                                   "lessonOrder": lesson.get("lessonOrder", position),
                                   "diagnosticCode": "verified" if media else failure_code(errors, len(candidates)),
                                   "candidateCount": len(candidates), "probeErrors": errors,
                                   "reason": "" if media else "; ".join(errors) or "No verified public media"}
            # Bound total probes, including single-route lessons, and preserve source order.
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                normalized = list(pool.map(normalize_lesson, enumerate(lessons)))
            normalized.sort(key=lambda item: (item["unitOrder"], item["lessonOrder"]))
            payload = {"kind": "education-lessons", "lessons": normalized,
                       "curriculum": course.get("curriculum", []),
                       "curriculumEvidence": course.get("curriculumEvidence", "")}
            encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()
            filename = "lessons/" + hashlib.sha256(encoded).hexdigest() + ".json"
            atomic(output / filename, payload)
            row = {k: course.get(k, "") for k in (
                "id", "title", "province", "city", "district", "schoolYear", "grade", "subject",
                "edition", "term", "cover", "source", "sourceUrl", "sourceRevision", "mappingEvidence", "yearEvidence",
                "stage", "resourceType", "courseType", "volume", "semester", "classificationEvidence")}
            row["applicableGrades"] = course["applicableGrades"]
            row["rawClassification"] = course["rawClassification"]
            row["scope"] = course.get("scope", "地区教材采用关系待核验")
            row["discoveryStatus"] = "metadata-only" if course.get("discoveryOnly") else "details-collected"
            row.update(lessonsUrl=filename, lessonCount=len(normalized),
                       playableCount=sum(bool(l["media"]) for l in normalized))
            courses.append(row)
        except Exception as error:
            failures.append({"course": course.get("id", ""), "error": str(error)})
    atomic(rejection_path, rejected)
    if not courses:
        atomic(output / "status.json", {"checkedAt": now().isoformat(), "courses": 0, "failures": failures,
                                       "discovery": discovery, "playableLessons": 0, "publication": "blocked"})
        raise ValueError("No valid courses: previous catalog retained")
    # A failed source must not erase previously published courses.
    if index.exists():
        previous = {c["id"]: c for c in old["courses"]}
        if failures or config.get("smartedu", {}).get("enabled"):
            previous.update({c["id"]: c for c in courses})
            courses = list(previous.values())
    accumulated.update({c["id"]: c for c in courses})
    if checkpoint is not None:
        failed_ids = {entry.get("course", "").removeprefix("smartedu:") for entry in failures}
        atomic(output / "discovery-state.json", {key: value for key, value in checkpoint.items() if key not in failed_ids})
    if config.get("smartedu", {}).get("enabled"):
        courses = list(accumulated.values())
    # Recompute availability: yesterday's successful probe is not today's usable route.
    for course in courses:
        from classification import normalize
        course.update(normalize(course))
        document = json.loads((output / course["lessonsUrl"]).read_text(encoding="utf-8"))
        changed = False
        for lesson in document["lessons"]:
            current = []
            for media in lesson.get("media", []):
                try:
                    if (media.get("verification") == "bounded-video-frame"
                            and dt.datetime.fromisoformat(media["validUntil"].replace("Z", "+00:00")) > now()):
                        current.append(media)
                except (KeyError, ValueError, TypeError):
                    pass
            if current != lesson.get("media", []):
                changed = True
                lesson["media"] = current
                lesson["status"] = "available" if current else "unavailable"
                lesson["diagnosticCode"] = "verified" if current else "verification-expired"
                lesson["reason"] = "" if current else "Media verification expired; awaiting a new public probe"
        if changed:
            encoded = json.dumps(document, ensure_ascii=False, sort_keys=True).encode()
            course["lessonsUrl"] = "lessons/" + hashlib.sha256(encoded).hexdigest() + ".json"
            atomic(output / course["lessonsUrl"], document)
        course["playableCount"] = sum(bool(lesson.get("media")) for lesson in document["lessons"])
        deadlines = [max(media["validUntil"] for media in lesson["media"])
                     for lesson in document["lessons"] if lesson.get("media")]
        # Course remains visible while at least one lesson is current; the client
        # independently filters expired media when opening individual lessons.
        course["playableUntil"] = max(deadlines) if deadlines else ""
    framework = json.loads(Path(__file__).with_name("framework.json").read_text(encoding="utf-8"))
    assignments = apply_assignments(courses, framework)
    framework["textbookAssignments"] = assignments["assignments"]
    today = now().date()
    start = today.year - (today.month < 9)
    # Selectable years are a browsing framework, not claims about course applicability.
    framework["schoolYears"] = [f"{year}-{year + 1}" for year in range(start, start - 5, -1)]
    framework["schoolYears"].append("未标注学年")
    accumulated.update({c["id"]: c for c in courses})
    atomic(staged, accumulated)
    coverage, diagnostics = {}, {}
    for course in courses:
        key = " / ".join(course.get(field) or "未标注" for field in ("province", "city", "district", "schoolYear", "grade", "subject", "edition", "term"))
        row = coverage.setdefault(key, {"courses": 0, "lessons": 0, "playableLessons": 0})
        row["courses"] += 1
        row["lessons"] += course["lessonCount"]
        row["playableLessons"] += course["playableCount"]
        lesson_document = json.loads((output / course["lessonsUrl"]).read_text(encoding="utf-8"))
        for lesson in lesson_document["lessons"]:
            code = lesson.get("diagnosticCode", "legacy-unclassified")
            diagnostics[code] = diagnostics.get(code, 0) + 1
    generated_at = now().isoformat()
    atomic(output / "coverage.json", {"generatedAt": generated_at, "groups": coverage})
    from coverage_audit import summarize, backfill_jobs
    baseline_path = Path(__file__).with_name("textbook-baseline.json")
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    documents, audit_courses = {}, []
    for course in courses:
        document = json.loads((output / course["lessonsUrl"]).read_text(encoding="utf-8"))
        documents[course["id"]] = document["lessons"]
        audit_courses.append({**course, "curriculum": document.get("curriculum", []),
                              "curriculumEvidence": document.get("curriculumEvidence", "")})
    audit = summarize(audit_courses, documents, baseline)
    atomic(output / "coverage-audit.json", {"generatedAt": generated_at, **audit})
    atomic(output / "backfill-jobs.json", {"generatedAt": generated_at,
                                         "jobs": backfill_jobs(audit_courses, audit)})
    playable_lessons = sum(c["playableCount"] for c in courses)
    publication = "ready" if playable_lessons else "ready-no-playable"
    atomic(output / "status.json", {"checkedAt": now().isoformat(), "courses": len(courses), "failures": failures,
                                   "discovery": discovery, "playableLessons": playable_lessons,
                                   "mediaDiagnostics": diagnostics,
                                   "publication": publication,
                                   "playableRequirement": "media is verified when present; metadata remains publishable"})
    if index.exists():
        atomic(output / "education.previous.json", old)
    courses.sort(key=lambda c: (-c["playableCount"], c["title"]))
    atomic(output / "directory.json", build_directory(courses, output, generated_at))
    registry = json.loads(Path(__file__).with_name("registry.json").read_text(encoding="utf-8"))
    atomic(index, {
        **framework,
        "sourceRegistry": registry,
        "kind": "education-index",
        "generatedAt": generated_at,
        "directory": "directory.json",
        "levels": ["province", "city", "district", "schoolYear", "grade", "subject", "edition", "term"],
        "courses": courses,
    })
    retained = {course["lessonsUrl"] for course in accumulated.values()}
    if (output / "education.previous.json").exists():
        retained.update(c["lessonsUrl"] for c in json.loads((output / "education.previous.json").read_text(encoding="utf-8"))["courses"])
    cutoff = time.time() - max(1, int(config.get("retainDays", 7))) * 86400
    for path in (output / "lessons").glob("*.json"):
        if path.relative_to(output).as_posix() not in retained and path.stat().st_mtime < cutoff:
            path.unlink()
    return len(courses)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("sources.json"))
    parser.add_argument("--output", type=Path, default=Path(__file__).parent.parent / "output" / "education")
    args = parser.parse_args()
    count = publish(json.loads(args.config.read_text(encoding="utf-8-sig")), args.output)
    print(f"Published {count} education courses")


if __name__ == "__main__":
    main()
