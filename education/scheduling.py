"""Use measured public-media gaps without guessing curriculum assignments."""
from collections import deque
import time

from classification import applicable_grades


def activate_backfill(checkpoint, jobs, limit=4):
    """Reopen bounded completed SmartEdu courses using published gap jobs."""
    if not isinstance(jobs, list):
        raise ValueError("Backfill jobs must be a list")
    limit = max(0, min(int(limit), 32))
    candidates, unsupported = [], set()
    targets, whole_courses = {}, set()
    for job in jobs:
        if not isinstance(job, dict) or job.get("action") != "recollect-public-course-detail":
            continue
        course = job.get("course")
        if not isinstance(course, str):
            continue
        if not course.startswith("smartedu:"):
            unsupported.add(course)
            continue
        ident = course.removeprefix("smartedu:")
        if isinstance(job.get("resourceLesson"), str) and job["resourceLesson"]:
            targets.setdefault(ident, set()).add(job["resourceLesson"])
        else:
            whole_courses.add(ident)
        if ident and ident in checkpoint and ident not in candidates:
            candidates.append(ident)
    candidates.sort()
    # Persist an identifier cursor, not a position in a changing list.
    cursor = checkpoint.get("_backfillCursor", "")
    if not isinstance(cursor, str):
        cursor = ""
    ordered = [ident for ident in candidates if ident > cursor]
    ordered.extend(ident for ident in candidates if ident <= cursor)
    selected = ordered[:limit]
    for ident in selected:
        checkpoint.pop(ident, None)
        details = checkpoint.setdefault("_details", {})
        state = details.get(ident)
        if ident not in whole_courses and isinstance(state, dict):
            requested = targets.get(ident, set())
            state["done"] = [lesson for lesson in state.get("done", [])
                             if lesson not in requested]
            for key in ("outcomes", "attempts"):
                values = state.get(key)
                if isinstance(values, dict):
                    for lesson in requested:
                        values.pop(lesson, None)
        else:
            details.pop(ident, None)
        # Reopened gaps must not jump ahead of untouched catalog records.
        checkpoint.setdefault("_attempts", {})[ident] = time.time_ns()
    if selected:
        checkpoint["_backfillCursor"] = selected[-1]
    return {"reopenedCourses": ["smartedu:" + ident for ident in selected],
            "unsupportedCourses": sorted(unsupported),
            "remainingCompletedCourses": len(candidates) - len(selected)}


def select_batch(pairs, attempts, batch, coverage=None):
    coverage = coverage or {}
    grades = coverage.get("grades") or {}
    cells = {}
    for cell in coverage.get("classificationCells") or []:
        key = tuple(cell.get(field, "") for field in ("grade", "subject", "edition", "term"))
        cells[key] = cells.get(key, 0) + cell.get("uniquePlayableVideos", 0)
    gaps = {}
    for gap in coverage.get("gaps") or []:
        if gap.get("course"):
            gaps[gap["course"]] = gaps.get(gap["course"], 0) + 1
        for course_id in gap.get("courseIds", []):
            gaps[course_id] = gaps.get(course_id, 0) + 1

    def grade(pair):
        tags = pair[1]
        names = applicable_grades({"grade": tags.get("zxxnj", "")})
        return names[0] if len(names) == 1 else tags.get("zxxnj") or tags.get("zxxxd", "")

    def priority(pair):
        ident = pair[0]["id"]
        tags = pair[1]
        key = (grade(pair), tags.get("zxxxk", "未标注学科"),
               tags.get("zxxbb", "未标注版本"), tags.get("zxxcc", "未标注册次"))
        # Expiring successful routes retain priority. Untouched records then
        # precede failures, even where the failed record has more missing nodes.
        attempt = attempts.get(ident, 0)
        return (min(attempt, 0), bool(attempt > 0), cells.get(key, 0),
                -gaps.get("smartedu:" + ident, 0), max(attempt, 0))

    buckets = {}
    for pair in sorted(pairs, key=priority):
        buckets.setdefault(grade(pair), deque()).append(pair)
    order = sorted(buckets, key=lambda name: (
        min(attempts.get(pair[0]["id"], 0) for pair in buckets[name]),
        grades.get(name, {}).get("uniquePlayableVideos", 0)))
    selected = []
    while len(selected) < batch and any(buckets.values()):
        for name in order:
            if buckets[name] and len(selected) < batch:
                selected.append(buckets[name].popleft())
    return selected
