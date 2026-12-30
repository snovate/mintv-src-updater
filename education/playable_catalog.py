"""Project collector state into a playable-only client catalog."""
import hashlib
import json


def project(courses, output, fresh, write):
    published, excluded = [], {"courses": 0, "lessons": 0}
    for original in courses:
        document = json.loads((output / original["lessonsUrl"]).read_text(encoding="utf-8"))
        lessons = []
        for source in document.get("lessons", []):
            media = [item for item in source.get("media", []) if fresh(item, margin_minutes=0)]
            if not media:
                excluded["lessons"] += 1
                continue
            lesson = {key: value for key, value in source.items()
                      if key not in ("probeErrors", "reason", "diagnosticCode", "candidateCount")}
            lesson.update(media=media, status="available")
            lessons.append(lesson)
        if not lessons:
            excluded["courses"] += 1
            continue
        payload = {"kind": "education-lessons", "lessons": lessons}
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()
        filename = "lessons/" + hashlib.sha256(encoded).hexdigest() + ".json"
        write(output / filename, payload)
        row = dict(original, lessonsUrl=filename, lessonCount=len(lessons),
                   playableCount=len(lessons),
                   playableUntil=max(item["validUntil"] for lesson in lessons for item in lesson["media"]))
        published.append(row)
    return published, excluded


def inventory(courses, output, fresh, include_expired=False):
    result = {}
    for course in courses:
        document = json.loads((output / course["lessonsUrl"]).read_text(encoding="utf-8"))
        for lesson in document.get("lessons", []):
            media = [item for item in lesson.get("media", [])
                     if include_expired or fresh(item, margin_minutes=0)]
            if not media:
                continue
            identity = json.dumps([course["id"], lesson["id"]], ensure_ascii=False)
            result[identity] = {
                "course": course["id"], "lesson": lesson["id"], "title": lesson["title"],
                **{key: course.get(key, "") for key in ("grade", "subject", "edition", "term")},
                "routes": sorted(json.dumps(
                    [item.get("resolver", ""), item.get("resourceId") or item["url"],
                     item.get("headers", {})], sort_keys=True) for item in media),
            }
    return result


def difference(before, after):
    added, removed, updated = [], [], []
    for key in sorted(after.keys() - before.keys()):
        added.append(after[key])
    for key in sorted(before.keys() - after.keys()):
        removed.append(before[key])
    for key in sorted(before.keys() & after.keys()):
        if before[key]["routes"] != after[key]["routes"]:
            updated.append(after[key])
    def public(rows):
        return [{key: value for key, value in row.items() if key != "routes"} for row in rows]
    return {"identity": "source course ID and lesson ID; not inferred cross-source equivalence",
            "before": len(before), "after": len(after),
            "added": public(added), "removed": public(removed), "routeUpdated": public(updated)}
