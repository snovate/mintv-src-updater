"""Report real coverage separately from an evidence-backed textbook baseline."""
from classification import GRADES, applicable_grades
from matching import https_evidence


def summarize(courses, documents, baseline, allow_absent_courses=False):
    grades = {g: {"catalogs": 0, "lessonAssociations": 0, "uniquePlayableVideos": 0}
              for g in GRADES}
    sources, unique, gaps = {}, set(), []
    cells = {}
    per_grade = {g: set() for g in GRADES}
    for course in courses:
        source = course.get("source") or "unclassified"
        row = sources.setdefault(source, {"catalogs": 0, "lessonAssociations": 0,
                                          "uniquePlayableVideos": 0})
        row["catalogs"] += 1
        lessons = documents.get(course["id"], [])
        playable = set()
        for lesson in lessons:
            evidence = next((value for value in (
                lesson.get("sourceUrl"), course.get("sourceUrl"),
                course.get("curriculumEvidence")) if https_evidence(value)), None)
            if (not lesson.get("media") and lesson.get("id")
                    and https_evidence(evidence)):
                gaps.append({"course": course["id"], "resourceLesson": lesson["id"],
                             "title": lesson.get("title", ""),
                             "evidenceUrl": evidence,
                             "reason": "no-verified-lesson-media"})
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
            key = (g, course.get("subject") or "未标注学科",
                   course.get("edition") or "未标注版本",
                   course.get("term") or "未标注册次",
                   course.get("volume") or "", course.get("module") or "")
            cell = cells.setdefault(key, {"catalogs": 0, "lessonAssociations": 0,
                                          "_videos": set()})
            cell["catalogs"] += 1
            cell["lessonAssociations"] += sum(bool(l.get("media")) for l in lessons)
            cell["_videos"].update(playable)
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
    book_ids, absent_courses = set(), set()
    known_courses = {course["id"] for course in courses}
    for book in baseline.get("textbooks", []):
        if not https_evidence(book.get("evidenceUrl")) or not book.get("id"):
            raise ValueError("Textbook baseline requires an ID and public HTTPS evidence")
        if book["id"] in book_ids:
            raise ValueError("Duplicate textbook baseline ID")
        book_ids.add(book["id"])
        course_ids = set(book.get("courseIds", []))
        if not course_ids or (not allow_absent_courses and not course_ids <= known_courses):
            raise ValueError("Textbook baseline requires existing scoped courses")
        absent_courses.update(course_ids - known_courses)
        available = {(course["id"], lesson["id"])
                     for course in courses if course["id"] in course_ids
                     for lesson in documents.get(course["id"], []) if lesson.get("media")}
        referenced = {}
        for course_id in course_ids:
            for resource in documents.get(course_id, []):
                referenced.setdefault(resource["id"], set()).add(course_id)
        lesson_ids = set()
        for lesson in book.get("lessons", []):
            if not lesson.get("id") or not lesson.get("title"):
                raise ValueError("Baseline lesson ID/title required")
            if lesson["id"] in lesson_ids:
                raise ValueError("Duplicate textbook baseline lesson ID")
            lesson_ids.add(lesson["id"])
            expected += 1
            references = set()
            for resource_id in lesson.get("resourceIds", []):
                owners = referenced.get(resource_id, set())
                if len(owners) > 1:
                    raise ValueError("Ambiguous textbook resource ID requires scoped resourceRefs")
                references.update((owner, resource_id) for owner in owners)
            for reference in lesson.get("resourceRefs", []):
                if reference.get("course") not in course_ids or not reference.get("lesson"):
                    raise ValueError("Textbook resource reference must be scoped to its courses")
                references.add((reference["course"], reference["lesson"]))
            if references & available:
                matched += 1
            else:
                gaps.append({"textbook": book["id"], "lesson": lesson["id"],
                             "title": lesson["title"], "reason": "no-verified-match",
                             "courseIds": sorted(course_ids),
                             "evidenceUrl": book["evidenceUrl"]})
    classification_cells = []
    for key, cell in sorted(cells.items(), key=lambda item: (GRADES.index(item[0][0]), item[0][1:])):
        classification_cells.append({
            **dict(zip(("grade", "subject", "edition", "term", "volume", "module"), key)),
            "catalogs": cell["catalogs"], "lessonAssociations": cell["lessonAssociations"],
            "uniquePlayableVideos": len(cell["_videos"])})
    return {"grades": grades, "sources": sources, "classificationCells": classification_cells,
            "uniquePlayableVideos": len(unique),
            "baselineStatus": "evidenced" if expected else "missing-evidenced-lesson-baseline",
            "expectedLessons": expected, "matchedLessons": matched,
            "absentBaselineCourses": sorted(absent_courses),
            "advertisedCurriculumNodes": tree_nodes, "matchedCurriculumNodes": matched_nodes,
            "coverageRatio": matched / expected if expected else None, "gaps": gaps}


def backfill_jobs(courses, audit):
    """Evidence-bearing missing chapters, never guessed media URLs."""
    indexed = {course["id"]: course for course in courses}
    jobs = {}
    for gap in audit.get("gaps", []):
        if gap.get("resourceLesson"):
            course = indexed.get(gap.get("course"))
            if not course or not https_evidence(gap.get("evidenceUrl")):
                continue
            key = (course["id"], "resource:" + gap["resourceLesson"])
            jobs[key] = {
                "course": course["id"], "curriculumNode": "",
                "resourceLesson": gap["resourceLesson"], "title": gap["title"],
                "grade": course.get("grade", ""), "subject": course.get("subject", ""),
                "edition": course.get("edition", ""), "term": course.get("term", ""),
                "sourceUrl": course.get("sourceUrl", ""),
                "evidenceUrl": gap["evidenceUrl"],
                "action": "recollect-public-course-detail",
            }
            continue
        if gap.get("textbook") and gap.get("lesson"):
            for course_id in gap.get("courseIds", []):
                course = indexed.get(course_id)
                if not course or not https_evidence(gap.get("evidenceUrl")):
                    continue
                key = (course_id, "textbook:" + gap["textbook"] + ":" + gap["lesson"])
                jobs[key] = {
                    "course": course_id, "curriculumNode": "",
                    "textbook": gap["textbook"], "baselineLesson": gap["lesson"],
                    "title": gap["title"], "grade": course.get("grade", ""),
                    "subject": course.get("subject", ""), "edition": course.get("edition", ""),
                    "term": course.get("term", ""), "sourceUrl": course.get("sourceUrl", ""),
                    "evidenceUrl": gap["evidenceUrl"],
                    "action": "recollect-public-course-detail",
                }
            continue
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
        job["course"], job["curriculumNode"], job.get("baselineLesson", ""),
        job.get("resourceLesson", "")))
