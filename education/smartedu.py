"""Read advertised public course metadata; never synthesize protected media URLs."""
import concurrent.futures
import json
import time
import urllib.error
import urllib.parse
from media import candidates as extract_candidates
from media import protected, restricted as requires_login
from classification import grade

BASE = "https://s-file-1.ykt.cbern.com.cn/zxx"
PUBLIC = "https://basic.smartedu.cn"
PARSER_REVISION = "public-detail-5"


def _retryable(error):
    if isinstance(error, urllib.error.HTTPError):
        return error.code in (408, 425, 429) or 500 <= error.code < 600
    if isinstance(error, urllib.error.URLError):
        return isinstance(error.reason, (TimeoutError, OSError)) or "timed out" in str(error).lower()
    return isinstance(error, (TimeoutError, OSError))


def collect(options, fetch, checkpoint=None, coverage=None):
    def read(url):
        for attempt in range(3):
            try:
                body, _, _ = fetch(url)
                return json.loads(body)
            except Exception as error:
                if attempt == 2 or not _retryable(error):
                    raise
                time.sleep(0.25 * (attempt + 1))

    def official(url):
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme != "https" or parsed.hostname not in ("s-file-1.ykt.cbern.com.cn", "s-file-2.ykt.cbern.com.cn"):
            raise ValueError("Unexpected public course shard")
        return read(url)

    version = read(BASE + "/ndrs/national_lesson/teachingmaterials/version/data_version.json")
    urls = version["urls"]
    if isinstance(urls, str):
        urls = urls.split(",")
    raw_courses = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        for chunk in pool.map(official, urls):
            raw_courses.extend(chunk)
    eligible = []
    for raw in raw_courses:
        tags = {t.get("tag_dimension_id"): t.get("tag_name", "") for t in (raw.get("tag_list") or [])}
        if raw.get("status") != "ONLINE" or tags.get("zxxxd") not in ("小学", "初中", "高中"):
            continue
        if options.get("ids") and raw["id"] not in options["ids"]:
            continue
        if options.get("grades") and grade(tags.get("zxxnj")) not in {
                grade(value) for value in options["grades"]}:
            continue
        eligible.append((raw, tags))
    eligible.sort(key=lambda pair: (pair[0].get("update_time", ""), pair[0]["id"]), reverse=True)
    limit = int(options.get("maxCourses", 0))
    if limit <= 0:
        limit = len(eligible)
    batch = max(1, int(options.get("batchSize", 96)))
    checkpoint = checkpoint if checkpoint is not None else {}
    def fingerprint(raw):
        return PARSER_REVISION + ":" + str(raw.get("update_time", ""))

    remaining = [pair for pair in eligible[:limit]
                 if checkpoint.get(pair[0]["id"]) != fingerprint(pair[0])]
    if not remaining:
        checkpoint.clear()
        remaining = eligible[:limit]
    progress = checkpoint.setdefault("_details", {})
    # Failed detail requests remain retryable without starving untouched courses.
    attempts = checkpoint.setdefault("_attempts", {})
    from scheduling import select_batch
    selected = select_batch(remaining, attempts, batch, coverage)
    errors = []
    for raw, _ in selected:
        attempts[raw["id"]] = time.time_ns()

    def metadata(pair):
        raw, tags = pair
        thumbs = (raw.get("custom_properties") or {}).get("thumbnails") or []
        return {"id": "smartedu:" + raw["id"], "title": raw["title"], "province": "全国通用教材",
                "schoolYear": "未标注学年", "grade": tags.get("zxxnj") or tags["zxxxd"],
                "subject": tags.get("zxxxk", "未标注学科"), "edition": tags.get("zxxbb", "未标注版本"),
                "term": tags.get("zxxcc", "未标注册次"), "cover": thumbs[0] if thumbs else "",
                "source": "国家中小学智慧教育平台", "sourceRevision": fingerprint(raw),
                "sourceUrl": PUBLIC + "/syncClassroom/textBook/" + raw["id"],
                "lessons": [], "scope": "全国教材参考，地区教材采用关系待核验"}

    def course(pair):
        raw, tags = pair
        ident = raw["id"]
        shards = official(BASE + f"/ndrs/national_lesson/teachingmaterials/{ident}/resources/parts.json")
        units, order, curriculum = {}, {}, []
        def walk(nodes, parents=()):
            for node in nodes or []:
                names = (*parents, node.get("title", ""))
                units[node["id"]] = " / ".join(n for n in names if n)
                order[node["id"]] = len(order)
                if not node.get("child_nodes") and node.get("title"):
                    curriculum.append({"id": node["id"], "title": node["title"],
                                       "path": units[node["id"]]})
                walk(node.get("child_nodes") or [], names)
        walk(official(BASE + f"/ndrv2/national_lesson/trees/{ident}.json"))
        lessons = []
        detail_budget = max(0, min(512, int(options.get("detailRequestsPerCourse", 512))))
        state = progress.get(ident, {})
        if state.get("revision") != fingerprint(raw):
            state = {"revision": fingerprint(raw), "done": [], "outcomes": {}}
        state.setdefault("outcomes", {})
        done = set(state.get("done", []))
        detail_attempts = state.setdefault("attempts", {})
        progress[ident] = state
        resources = {}
        for shard in shards or []:
            for lesson in official(shard) or []:
                resources.setdefault(lesson["id"], lesson)
        positions = {key: position for position, key in enumerate(resources)}
        for lesson in sorted(resources.values(),
                             key=lambda item: detail_attempts.get(item["id"], 0)):
                if lesson.get("status") != "ONLINE":
                    continue
                relations = lesson.get("relations") or {}
                related = (relations.get("course_resource") or []) + (relations.get("national_course_resource") or [])
                videos = [r for r in related if r.get("resource_type_code") == "micro_lesson_video"]
                if not videos:
                    continue
                candidates = []
                candidate_discovery = "catalog"
                # Only explicit, publicly advertised URL fields qualify. Empty ti_items do not
                # license guessing a CDN path from a thumbnail or bypassing a media-detail 403.
                for video in videos:
                    candidates.extend(extract_candidates(video))
                discovery_errors = []
                detail_deferred = False
                restricted = any(protected(video) or requires_login(video) for video in videos)
                if not candidates and lesson["id"] in done:
                    outcome = state["outcomes"].get(lesson["id"], "no-public-media")
                    restricted = restricted or outcome == "protected"
                    if outcome == "candidate":
                        detail_deferred = True
                    elif outcome == "protected":
                        discovery_errors.append("Protected media requires supported authorized playback")
                    else:
                        discovery_errors.append("No explicit public media URL advertised in public detail")
                elif not candidates and not detail_budget:
                    detail_deferred = True
                    discovery_errors.append("Public lesson detail deferred by request budget")
                elif not candidates and detail_budget:
                    detail_budget -= 1
                    detail_attempts[lesson["id"]] = max(detail_attempts.values(), default=0) + 1
                    candidate_discovery = "public-detail"
                    # Public lesson detail only; no token acquisition or storage-path guessing.
                    sections = [section for key, section in (
                        ("national_course_resource", "national_lesson/resources/details"),
                        ("course_resource", "resources")) if relations.get(key)]
                    detail_url = ""
                    for section in sections:
                        url = BASE + f"/ndrv2/{section}/{urllib.parse.quote(lesson['id'], safe='')}.json"
                        try:
                            detail = official(url)
                            detail_relations = detail.get("relations") or {}
                            for key in ("course_resource", "national_course_resource"):
                                for video in detail_relations.get(key) or []:
                                    if video.get("resource_type_code") == "micro_lesson_video":
                                        restricted |= protected(video) or requires_login(video)
                                        found = extract_candidates(video)
                                        if found and not detail_url:
                                            detail_url = url
                                        candidates.extend(found)
                        except Exception as error:
                            discovery_errors.append("Public lesson detail: " + url + ": " + str(error))
                    detail_url = detail_url or BASE + f"/ndrv2/{sections[0]}/{urllib.parse.quote(lesson['id'], safe='')}.json"
                    if not candidates and not discovery_errors:
                        done.add(lesson["id"])
                        state["outcomes"][lesson["id"]] = (
                            "protected" if restricted else "no-public-media")
                if restricted and not candidates and not any(
                        "Protected media requires" in error for error in discovery_errors):
                    discovery_errors.append("Protected media requires supported authorized playback")
                if not candidates and not restricted and not discovery_errors and not detail_deferred:
                    discovery_errors.append("No explicit public media URL advertised")
                chapters = lesson.get("chapter_ids", [])
                chapter = chapters[-1] if chapters else ""
                lessons.append({"id": lesson["id"], "title": lesson.get("title", ""),
                                "sourceUrl": detail_url if candidate_discovery == "public-detail" else
                                PUBLIC + "/syncClassroom/textBook/" + ident,
                                "publishedAt": lesson.get("update_time", ""),
                                "chapterIds": chapters,
                                "unit": units.get(chapter, ""), "unitOrder": order.get(chapter, len(order)),
                                "lessonOrder": positions[lesson["id"]], "candidates": candidates,
                                "candidateDiscovery": candidate_discovery if candidates else "none",
                                "detailDeferred": detail_deferred and not restricted,
                                "discoveryErrors": discovery_errors})
        state["done"] = sorted(done)
        lessons.sort(key=lambda item: (item["unitOrder"], item["lessonOrder"]))
        return {**metadata(pair), "lessons": lessons, "curriculum": curriculum,
                "curriculumEvidence": BASE + f"/ndrv2/national_lesson/trees/{ident}.json"}

    result = []
    completed = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(course, pair): pair[0]["id"] for pair in selected}
        for future in concurrent.futures.as_completed(futures):
            try:
                result.append(future.result())
                raw = next(pair[0] for pair in selected if pair[0]["id"] == futures[future])
                if not any("deferred by request budget" in error
                           or error.startswith("Public lesson detail: ")
                           for lesson in result[-1]["lessons"]
                           for error in lesson.get("discoveryErrors", [])):
                    checkpoint[raw["id"]] = fingerprint(raw)
                    attempts.pop(raw["id"], None)
                    progress.pop(raw["id"], None)
                    completed += 1
            except Exception as error:
                errors.append({"course": futures[future], "error": str(error)})
    collected = len(result)
    if options.get("includeMetadata"):
        detailed_ids = {row["id"] for row in result}
        result.extend({**metadata(pair), "discoveryOnly": True}
                      for pair in eligible[:limit] if "smartedu:" + pair[0]["id"] not in detailed_ids)
    detail_outcomes = {"catalogCandidates": 0, "publicDetailCandidates": 0,
                       "noExplicitPublicMedia": 0, "protected": 0,
                       "deferred": 0, "detailFailures": 0}
    for item in result:
        for lesson in item.get("lessons", []):
            if lesson.get("candidateDiscovery") == "catalog":
                detail_outcomes["catalogCandidates"] += 1
            elif lesson.get("candidateDiscovery") == "public-detail":
                detail_outcomes["publicDetailCandidates"] += 1
            errors_for_lesson = lesson.get("discoveryErrors", [])
            if any(error.startswith("Public lesson detail: ") for error in errors_for_lesson):
                detail_outcomes["detailFailures"] += 1
            if any("deferred by request budget" in error for error in errors_for_lesson):
                detail_outcomes["deferred"] += 1
            if any("Protected media requires" in error for error in errors_for_lesson):
                detail_outcomes["protected"] += 1
            if any("No explicit public media URL" in error for error in errors_for_lesson):
                detail_outcomes["noExplicitPublicMedia"] += 1
    return result, {"moduleVersion": version.get("module_version"), "parserRevision": PARSER_REVISION,
                    "eligible": len(eligible),
                    "selected": len(selected), "collected": collected,
                    "metadata": len(result) if options.get("includeMetadata") else collected,
                    "completed": completed,
                    "incomplete": collected - completed,
                    "failed": len(selected) - collected,
                    "remaining": len(remaining) - completed, "errors": errors,
                    "detailOutcomes": detail_outcomes,
                    "scope": "Public metadata, not verified provincial textbook assignments"}
