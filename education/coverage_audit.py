"""Report real coverage separately from an evidence-backed textbook baseline."""
from classification import GRADES, applicable_grades


def summarize(courses, documents, baseline):
    grades = {g: {"catalogs": 0, "lessonAssociations": 0, "uniquePlayableVideos": 0}
              for g in GRADES}
    sources, unique, gaps = {}, set(), []
    per_grade = {g: set() for g in GRADES}
    for course in courses:
        source = course.get("source") or "unclassified"
        row = sources.setdefault(source, {"catalogs": 0, "lessonAssociations": 0,
                                          "uniquePlayableVideos": 0})
        row["catalogs"] += 1
        lessons = documents.get(course["id"], [])
        playable = set()
        for lesson in lessons:
            for media in lesson.get("media", []):
                # Public resolver IDs survive refreshed/signed transport URLs.
                identity = ((media["resolver"], media["resourceId"])
                            if media.get("resourceId") and media.get("resolver")
                            else ("url", media["url"]))
                playable.add(identity)
        row["lessonAssociations"] += sum(bool(l.get("media")) for l in lessons)
        row.setdefault("_videos", set()).update(playable)
        unique.update(playable)
        for g in applicable_grades(course):
            grades[g]["catalogs"] += 1
            grades[g]["lessonAssociations"] += sum(bool(l.get("media")) for l in lessons)
            per_grade[g].update(playable)
    for row in sources.values():
        row["uniquePlayableVideos"] = len(row.pop("_videos", set()))
    for g in GRADES:
        grades[g]["uniquePlayableVideos"] = len(per_grade[g])
        if not per_grade[g]:
            gaps.append({"grade": g, "reason": "no-verified-public-media"})
    tree_nodes, matched_nodes = 0, 0
    for course in courses:
        nodes = course.get("curriculum") or []
        if not nodes or not course.get("curriculumEvidence", "").startswith("https://"):
            continue
        chapters = {chapter for lesson in documents.get(course["id"], []) if lesson.get("media")
                    for chapter in lesson.get("chapterIds", [])}
        for node in nodes:
            tree_nodes += 1
            if node["id"] in chapters:
                matched_nodes += 1
            else:
                gaps.append({"course": course["id"], "curriculumNode": node["id"],
                             "title": node["title"], "reason": "no-verified-chapter-resource"})
    expected, matched = 0, 0
    for book in baseline.get("textbooks", []):
        if not book.get("evidenceUrl", "").startswith("https://") or not book.get("id"):
            raise ValueError("Textbook baseline requires an ID and public HTTPS evidence")
        course_ids = set(book.get("courseIds", []))
        available = {lesson["id"] for course in courses if course["id"] in course_ids
                     for lesson in documents.get(course["id"], []) if lesson.get("media")}
        for lesson in book.get("lessons", []):
            if not lesson.get("id") or not lesson.get("title"):
                raise ValueError("Baseline lesson ID/title required")
            expected += 1
            if set(lesson.get("resourceIds", [])) & available:
                matched += 1
            else:
                gaps.append({"textbook": book["id"], "lesson": lesson["id"],
                             "title": lesson["title"], "reason": "no-verified-match"})
    return {"grades": grades, "sources": sources, "uniquePlayableVideos": len(unique),
            "baselineStatus": "evidenced" if expected else "missing-evidenced-lesson-baseline",
            "expectedLessons": expected, "matchedLessons": matched,
            "advertisedCurriculumNodes": tree_nodes, "matchedCurriculumNodes": matched_nodes,
            "coverageRatio": matched / expected if expected else None, "gaps": gaps}


def backfill_jobs(courses, audit):
    """Evidence-bearing missing chapters, never guessed media URLs."""
    indexed = {course["id"]: course for course in courses}
    jobs = {}
    for gap in audit.get("gaps", []):
        course = indexed.get(gap.get("course"))
        if not course or not gap.get("curriculumNode"):
            continue
        key = (course["id"], gap["curriculumNode"])
        jobs[key] = {
            "course": course["id"], "curriculumNode": gap["curriculumNode"],
            "title": gap["title"], "grade": course.get("grade", ""),
            "subject": course.get("subject", ""), "edition": course.get("edition", ""),
            "term": course.get("term", ""), "sourceUrl": course.get("sourceUrl", ""),
            "evidenceUrl": course["curriculumEvidence"],
            "action": "recollect-public-course-detail",
        }
    return sorted(jobs.values(), key=lambda job: (
        audit["grades"].get(job["grade"], {}).get("uniquePlayableVideos", 0),
        job["course"], job["curriculumNode"]))
