"""Audit a local education snapshot without asserting playback or completeness."""
import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path

from coverage_audit import summarize


def audit(index_path, reference, baseline=None):
    if reference.tzinfo is None:
        raise ValueError("Reference time must include a timezone")
    index_path = Path(index_path).resolve()
    root = index_path.parent
    raw = index_path.read_bytes()
    index = json.loads(raw.decode("utf-8-sig"))
    issues, documents, seen = [], {}, set()
    try:
        generated = dt.datetime.fromisoformat(index["generatedAt"].replace("Z", "+00:00"))
        if generated.tzinfo is None:
            raise ValueError("Missing timezone")
        if generated > reference:
            issues.append({"reason": "snapshot-time-after-reference"})
    except (KeyError, TypeError, ValueError, AttributeError):
        issues.append({"reason": "invalid-snapshot-time"})
    courses = index.get("courses")
    if not isinstance(courses, list):
        raise ValueError("Catalog courses must be a list")
    associations, readable_references = 0, 0
    course_documents = {}
    fresh_media = 0
    for course in courses:
        ident = course.get("id")
        if not ident or ident in seen:
            issues.append({"course": ident, "reason": "missing-or-duplicate-course-id"})
            continue
        seen.add(ident)
        relative = course.get("lessonsUrl")
        if not isinstance(relative, str) or not relative:
            issues.append({"course": ident, "reason": "missing-lesson-reference"})
            continue
        target = (root / relative).resolve()
        if Path(relative).is_absolute() or not target.is_relative_to(root):
            issues.append({"course": ident, "reason": "outside-snapshot"})
            continue
        try:
            content = target.read_bytes()
            document = json.loads(content.decode("utf-8-sig"))
            lessons = document["lessons"]
            if not isinstance(lessons, list):
                raise ValueError("Lessons must be a list")
            lesson_ids = [lesson["id"] for lesson in lessons]
            if len(set(lesson_ids)) != len(lesson_ids):
                raise ValueError("Duplicate lesson IDs")
            playable = sum(bool(lesson.get("media")) for lesson in lessons)
            if "playableCount" in course and course["playableCount"] != playable:
                issues.append({"course": ident, "reason": "playable-count-mismatch"})
            if "lessonCount" in course and course["lessonCount"] != len(lessons):
                issues.append({"course": ident, "reason": "lesson-count-mismatch"})
            for lesson in lessons:
                for media in lesson.get("media", []):
                    try:
                        expires = dt.datetime.fromisoformat(
                            media["validUntil"].replace("Z", "+00:00"))
                        if expires.tzinfo is None:
                            raise ValueError("Missing timezone")
                        checked = dt.datetime.fromisoformat(
                            media["checkedAt"].replace("Z", "+00:00"))
                        if checked.tzinfo is None:
                            raise ValueError("Missing timezone")
                        if checked > reference:
                            issues.append({"course": ident, "lesson": lesson["id"],
                                           "reason": "media-verification-after-reference"})
                        elif expires <= reference:
                            issues.append({"course": ident, "lesson": lesson["id"],
                                           "reason": "media-verification-expired"})
                        elif media.get("verification") != "bounded-video-frame":
                            issues.append({"course": ident, "lesson": lesson["id"],
                                           "reason": "media-verification-missing"})
                        else:
                            fresh_media += 1
                    except (KeyError, TypeError, ValueError, AttributeError):
                        issues.append({"course": ident, "lesson": lesson["id"],
                                       "reason": "invalid-media-verification-time"})
            associations += sum(bool(lesson.get("media")) for lesson in lessons)
            readable_references += 1
            documents[relative] = hashlib.sha256(content).hexdigest()
            course_documents[ident] = lessons
        except (OSError, ValueError, KeyError, TypeError) as error:
            issues.append({"course": ident, "reason": "unreadable-or-invalid-lesson-document",
                           "errorType": type(error).__name__})
    temporal_reasons = {
        "snapshot-time-after-reference", "invalid-snapshot-time",
        "media-verification-after-reference", "media-verification-expired",
        "invalid-media-verification-time",
    }
    integrity_issues = [issue for issue in issues
                        if issue["reason"] not in temporal_reasons]
    temporal_issues = [issue for issue in issues
                       if issue["reason"] in temporal_reasons]
    coverage = None
    coverage_error = None
    try:
        coverage = summarize(courses, course_documents, baseline or {"textbooks": []})
    except (ValueError, KeyError, TypeError) as error:
        coverage_error = str(error)
    return {"referenceTime": reference.isoformat(),
            "snapshotTime": index.get("generatedAt"),
            "indexSha256": hashlib.sha256(raw).hexdigest(),
            "courses": len(courses), "readableCourseReferences": readable_references,
            "readableLessonDocuments": len(documents),
            "publishedMediaAssociations": associations,
            "freshVerifiedMediaReferences": fresh_media,
            "integrityStatus": "failed" if integrity_issues else "passed",
            "temporalStatus": "failed" if temporal_issues else "passed",
            "coverageStatus": "not-certified",
            "coverage": coverage,
            "coverageError": coverage_error,
            "coverageScope": (
                "Published resource inventory, not independently verified playback; "
                "an empty textbook baseline cannot establish curriculum completeness"),
            "lessonDocumentHashes": documents, "issues": issues,
            "status": "passed" if not issues and coverage_error is None else "failed",
            "scope": "Local snapshot integrity only; not current playback or curriculum completeness"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", required=True, type=Path)
    parser.add_argument("--reference-time", required=True)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--textbook-baseline", type=Path)
    args = parser.parse_args()
    reference = dt.datetime.fromisoformat(args.reference_time.replace("Z", "+00:00"))
    baseline = (json.loads(args.textbook_baseline.read_text(encoding="utf-8-sig"))
                if args.textbook_baseline else None)
    report = audit(args.index, reference, baseline)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: report[key] for key in (
        "status", "courses", "readableLessonDocuments", "publishedMediaAssociations")},
        ensure_ascii=False))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
