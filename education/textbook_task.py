"""Rebuild official textbook audit evidence without a local catalog prerequisite."""
import argparse
import concurrent.futures
import datetime as dt
import json
from pathlib import Path
import re
import time
import urllib.error
import urllib.parse

from collect_textbooks import collect_book, BASE
from update import atomic, fetch, now, publisher_lock


def enumerate_books(transport=fetch):
    def read(url):
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme != "https" or parsed.hostname not in (
                "s-file-1.ykt.cbern.com.cn", "s-file-2.ykt.cbern.com.cn"):
            raise ValueError("Unexpected textbook catalog host")
        last_error = None
        for attempt in range(3):
            try:
                return json.loads(transport(url)[0])
            except (OSError, TimeoutError, urllib.error.URLError,
                    json.JSONDecodeError) as error:
                if isinstance(error, urllib.error.HTTPError) and (
                        error.code != 429 and error.code < 500):
                    raise
                last_error = error
                if attempt < 2:
                    time.sleep(attempt + 1)
        raise last_error
    version = read(BASE + "/ndrs/national_lesson/teachingmaterials/version/data_version.json")
    urls = version["urls"]
    if isinstance(urls, str):
        urls = urls.split(",")
    books = {}
    identities = set()
    for url in urls:
        for row in read(url):
            tags = {tag.get("tag_dimension_id"): tag.get("tag_name", "")
                    for tag in row.get("tag_list") or []}
            if row.get("status") != "ONLINE" or tags.get("zxxxd") not in ("小学", "初中", "高中"):
                continue
            if not re.fullmatch(r"[a-fA-F0-9-]{36}", row["id"]):
                raise ValueError("Invalid textbook identity")
            ident = "smartedu:" + row["id"]
            if ident in identities:
                raise ValueError("Duplicate official textbook identity")
            identities.add(ident)
            books[ident] = {"id": ident, "title": row["title"], "grade": tags.get("zxxnj", ""),
                            "subject": tags.get("zxxxk", ""), "edition": tags.get("zxxbb", ""),
                            "term": tags.get("zxxcc", ""), "sourceRevision": str(row.get("update_time", ""))}
    if not books:
        raise ValueError("Empty official textbook enumeration; prior audit retained")
    return books


def rebuild(runtime, batch=32, transport=fetch, collector=collect_book, refresh=False):
    runtime = Path(runtime)
    with publisher_lock(runtime):
        audit = runtime / "audit"
        path = audit / "textbook-baseline.json"
        baseline = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"textbooks": []}
        checkpoint = audit / "textbook-progress.json"
        state = json.loads(checkpoint.read_text(encoding="utf-8")) if checkpoint.exists() else {}
        books = enumerate_books(transport)
        saved = {row["id"]: row for row in baseline["textbooks"]}
        reference = now()
        def priority(row):
            previous = state.get(row["id"], {})
            changed = previous.get("revision") != row["sourceRevision"]
            return (not changed, previous.get("attemptedAt", ""))
        eligible = []
        for row in books.values():
            previous = state.get(row["id"], {})
            if (refresh or previous.get("revision") != row["sourceRevision"]
                    or not previous.get("completed")
                    or previous.get("attemptedAt", "") < (reference - dt.timedelta(days=30)).isoformat()):
                eligible.append(row)
        selected = sorted(eligible, key=priority)[:max(1, min(batch, 128))]
        errors = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            futures = {pool.submit(collector, row, audit / "evidence", True, transport): row
                       for row in selected}
            for future in concurrent.futures.as_completed(futures):
                row = futures[future]
                entry = {"revision": row["sourceRevision"], "attemptedAt": reference.isoformat(),
                         "completed": False}
                try:
                    saved[row["id"]] = future.result()
                    entry["completed"] = True
                except Exception as error:
                    errors.append({"course": row["id"], "error": str(error)})
                state[row["id"]] = entry
                atomic(checkpoint, state)
                atomic(path, {"generatedAt": reference.isoformat(),
                              "textbooks": [saved[key] for key in sorted(saved) if key in books]})
        report = {"generatedAt": reference.isoformat(), "eligible": len(books),
                  "selected": len(selected), "completedThisRun": len(selected) - len(errors),
                  "remaining": len(eligible) - len(selected) + len(errors),
                  "errors": errors, "scope": "Official national textbook references; not playable video count"}
        atomic(audit / "textbook-report.json", report)
        snapshot = audit / "history" / str(reference.year) / "textbook-baseline.json"
        if path.exists():
            atomic(snapshot, json.loads(path.read_text(encoding="utf-8")))
        for year in (audit / "history").glob("*"):
            if year.is_dir() and year.name.isdigit() and int(year.name) < reference.year - 4:
                for child in year.glob("*.json"):
                    child.unlink()
                if not any(year.iterdir()):
                    year.rmdir()
        return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, default=Path(__file__).parent.parent / "runtime" / "education")
    parser.add_argument("--batch", type=int, default=32)
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    print(json.dumps(rebuild(args.runtime, args.batch, refresh=args.refresh), ensure_ascii=True))
