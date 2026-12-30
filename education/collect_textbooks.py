"""Collect complete, resumable official textbook evidence for an existing index."""
import argparse
import concurrent.futures
import hashlib
import json
from pathlib import Path
import time
import urllib.parse

from record_textbook import record_bundle
from update import atomic, fetch

BASE = "https://s-file-1.ykt.cbern.com.cn/zxx"


def collect_book(course, evidence, refresh=False, transport=fetch):
    ident = course["id"].removeprefix("smartedu:")
    # The index supplies identities, but never filesystem paths or endpoint URLs.
    import re
    if not re.fullmatch(r"[a-fA-F0-9-]{36}", ident):
        raise ValueError("Invalid official textbook identity")
    directory = evidence / ident
    directory.mkdir(parents=True, exist_ok=True)

    def read(url, name):
        parsed = urllib.parse.urlsplit(url)
        if (parsed.scheme != "https"
                or parsed.hostname not in ("s-file-1.ykt.cbern.com.cn", "s-file-2.ykt.cbern.com.cn")
                or parsed.username or parsed.password or parsed.query or parsed.fragment):
            raise ValueError("Official public evidence URL required")
        target = directory / name
        sidecar = directory / (name + ".source.json")
        if target.is_file() and sidecar.is_file() and not refresh:
            body = target.read_bytes()
            saved = json.loads(sidecar.read_text(encoding="utf-8"))
            if (saved.get("url") == url and saved.get("sha256") ==
                    hashlib.sha256(body).hexdigest()):
                return json.loads(body), saved["sha256"]
        for attempt in range(3):
            try:
                body, final, _ = transport(url)
                if final != url:
                    raise ValueError("Textbook evidence redirected; review required")
                document = json.loads(body)
                digest = hashlib.sha256(body).hexdigest()
                temporary = directory / (name + ".tmp")
                temporary.write_bytes(body)
                temporary.replace(target)
                atomic(sidecar, {"url": url, "sha256": digest})
                return document, digest
            except Exception as error:
                from smartedu import _retryable
                if attempt == 2 or not _retryable(error):
                    raise
                time.sleep(0.25 * (attempt + 1))

    tree_url = BASE + f"/ndrv2/national_lesson/trees/{ident}.json"
    manifest_url = BASE + f"/ndrs/national_lesson/teachingmaterials/{ident}/resources/parts.json"
    tree, tree_hash = read(tree_url, "tree.json")
    manifest, manifest_hash = read(manifest_url, "parts.json")
    if not isinstance(manifest, list) or not manifest or len(manifest) > 100:
        raise ValueError("Invalid or excessive textbook shard manifest")
    shards = []
    prefix = f"/zxx/ndrs/national_lesson/teachingmaterials/{ident}/resources/"
    for number, url in enumerate(manifest):
        if not isinstance(url, str) or not urllib.parse.urlsplit(url).path.startswith(prefix):
            raise ValueError("Foreign textbook resource shard")
        rows, digest = read(url, f"resources-{number}.json")
        shards.append({"url": url, "sha256": digest, "resources": rows})
    return record_bundle(course, tree, tree_url, tree_hash, manifest_url,
                         manifest_hash, manifest, shards)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", required=True, type=Path)
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--evidence", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    index = json.loads(args.index.read_text(encoding="utf-8-sig"))
    courses = [course for course in index["courses"]
               if course["id"].startswith("smartedu:")]
    if len({course["id"] for course in courses}) != len(courses):
        raise ValueError("Duplicate textbook identities in index")
    baseline = json.loads(args.baseline.read_text(encoding="utf-8-sig"))
    books = {book["id"]: book for book in baseline["textbooks"]}
    report = {"scope": "All SmartEdu textbooks in the supplied index; national references only",
              "indexSha256": hashlib.sha256(args.index.read_bytes()).hexdigest(),
              "selected": len(courses), "completed": [], "errors": []}
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(8, args.workers))) as pool:
        futures = {pool.submit(collect_book, course, args.evidence, args.refresh): course["id"]
                   for course in courses}
        for number, future in enumerate(concurrent.futures.as_completed(futures), 1):
            ident = futures[future]
            try:
                book = future.result()
                books[ident] = book
                report["completed"].append({
                    "id": ident, "nodes": len(book["lessons"]),
                    "nodesWithResources": sum(bool(row["resourceRefs"]) for row in book["lessons"])})
            except Exception as error:
                report["errors"].append({"id": ident, "error": str(error)})
            if number % 25 == 0 or number == len(courses):
                baseline["textbooks"] = sorted(books.values(), key=lambda book: book["id"])
                atomic(args.baseline, baseline)
                atomic(args.report, report)
                print(json.dumps({"processed": number, "selected": len(courses),
                                  "completed": len(report["completed"]),
                                  "failed": len(report["errors"])}, ensure_ascii=True), flush=True)
    raise SystemExit(1 if report["errors"] else 0)


if __name__ == "__main__":
    main()
