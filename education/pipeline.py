"""Separate durable collector data from the public education snapshot."""
import hashlib
import json
from pathlib import Path
import shutil
import time

from update import atomic, publish, publisher_lock, _media_is_fresh, now


def document(root, relative):
    if not isinstance(relative, str) or "\\" in relative:
        raise ValueError("Invalid snapshot reference")
    reference = root / relative
    if reference.is_symlink() or any(parent.is_symlink() for parent in reference.parents):
        raise ValueError("Snapshot reference must not use symbolic links")
    path = reference.resolve()
    if not path.is_relative_to(root.resolve()) or Path(relative).is_absolute():
        raise ValueError("Snapshot reference outside education output")
    return json.loads(path.read_text(encoding="utf-8"))


def validate(root):
    index = document(root, "education.json")
    directory = index.get("directory", "directory.json")
    if directory != "directory.json" and not directory.startswith("directories/"):
        raise ValueError("Invalid directory reference")
    document(root, directory)
    seen = set()
    for course in index["courses"]:
        if course["id"] in seen:
            raise ValueError("Duplicate published course")
        seen.add(course["id"])
        relative = course["lessonsUrl"]
        if not relative.startswith("lessons/"):
            raise ValueError("Invalid lesson reference")
        lessons = document(root, relative)["lessons"]
        if not lessons or len(lessons) != course["playableCount"]:
            raise ValueError("Published course must contain verified lessons")
        if course["lessonCount"] != len(lessons):
            raise ValueError("Incorrect published lesson count")
        ids = set()
        for lesson in lessons:
            if lesson["id"] in ids:
                raise ValueError("Duplicate published lesson")
            ids.add(lesson["id"])
            if not lesson.get("media") or not all(
                    _media_is_fresh(item, margin_minutes=0) for item in lesson["media"]):
                raise ValueError("Unverified or expired published media")
    return index


def promote(collector, output):
    """Write immutable dependencies first and switch the entry index last."""
    index = validate(collector)
    output.mkdir(parents=True, exist_ok=True)
    for course in index["courses"]:
        relative = course["lessonsUrl"]
        atomic(output / relative, document(collector, relative))
    directory = document(collector, "directory.json")
    encoded = json.dumps(directory, ensure_ascii=False, sort_keys=True).encode()
    relative = "directories/" + hashlib.sha256(encoded).hexdigest() + ".json"
    atomic(output / relative, directory)
    # Framework is a browsing template, not a claim of regional adoption.
    framework = json.loads(Path(__file__).with_name("framework.json").read_text(encoding="utf-8"))
    for key in ("schoolYears", "textbookAssignments"):
        if key in index:
            framework[key] = index[key]
    atomic(output / "framework.json", framework)
    published = {**index, "directory": relative}
    atomic(output / "education.json", published)
    return published


def migrate_legacy(output, collector, runtime):
    """Retain legacy evidence before removing it from the client publish area."""
    if (collector / "education.json").exists() or not (output / "education.json").exists():
        return
    backup = runtime / "migration-backup"
    shutil.copytree(output, backup, dirs_exist_ok=True)
    shutil.copytree(backup, collector, dirs_exist_ok=True)


def clean_public(output, index, retain_days):
    cutoff = time.time() - max(1, retain_days) * 86400
    keep = {"education.json", "framework.json", index["directory"]}
    keep.update(course["lessonsUrl"] for course in index["courses"])
    for path in list(output.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(output).as_posix()
        if relative in keep:
            continue
        # Retain old immutable dependencies for clients holding a previous index.
        if relative.startswith(("lessons/", "directories/")) and path.stat().st_mtime >= cutoff:
            if relative.startswith("directories/"):
                continue
            try:
                legacy = document(output, relative)
            except (OSError, ValueError):
                path.unlink()
                continue
            if (not any(key in legacy for key in ("curriculum", "curriculumEvidence"))
                    and all(lesson.get("media") and not any(
                        key in lesson for key in ("probeErrors", "diagnosticCode", "reason"))
                            for lesson in legacy.get("lessons", []))):
                continue
        path.unlink()


def run(config, output, runtime):
    started = time.monotonic()
    output, runtime = Path(output).resolve(), Path(runtime).resolve()
    if output == runtime or output.is_relative_to(runtime) or runtime.is_relative_to(output):
        raise ValueError("Runtime and client output must be independent directories")
    collector = runtime / "collector"
    with publisher_lock(runtime):
        if output.exists() and any(path.is_symlink() for path in output.rglob("*")):
            raise ValueError("Public output must not contain symbolic links")
        migrate_legacy(output, collector, runtime)
        baseline = runtime / "audit" / "textbook-baseline.json"
        if not baseline.exists():
            atomic(baseline, {"generatedAt": now().isoformat(), "textbooks": []})
        options = {**config, "_baselinePath": str(baseline), "textbookAudit": True}
        try:
            publish(options, collector)
            index = promote(collector, output)
        except Exception:
            atomic(runtime / "last-run.json", {
                "checkedAt": now().isoformat(), "publication": "failed",
                "previousPublicSnapshotRetained": True})
            raise
        clean_public(output, index, int(config.get("retainDays", 7)))
        atomic(runtime / "last-run.json", {
            "checkedAt": now().isoformat(), "publication": "ready",
            "courses": len(index["courses"]),
            "playableLessons": sum(row["playableCount"] for row in index["courses"]),
            "durationSeconds": round(time.monotonic() - started, 3)})
        return len(index["courses"])
