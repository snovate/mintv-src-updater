"""Record an explicit textbook tree and its advertised resource associations."""
import argparse
import hashlib
import json
from pathlib import Path
import urllib.parse

from update import atomic


def record(course, tree, resources, tree_url, resources_url, hashes):
    prefix = "smartedu:"
    if not course.get("id", "").startswith(prefix):
        raise ValueError("An existing SmartEdu textbook course is required")
    ident = course["id"][len(prefix):]
    expected_path = f"/zxx/ndrv2/national_lesson/trees/{ident}.json"
    for url in (tree_url, resources_url):
        target = urllib.parse.urlsplit(url)
        if (target.scheme != "https"
                or target.hostname not in ("s-file-1.ykt.cbern.com.cn", "s-file-2.ykt.cbern.com.cn")
                or target.username or target.password or target.query or target.fragment):
            raise ValueError("Official public evidence URL required")
    if urllib.parse.urlsplit(tree_url).path != expected_path:
        raise ValueError("Tree evidence belongs to another textbook")
    if not urllib.parse.urlsplit(resources_url).path.startswith(
            f"/zxx/ndrs/national_lesson/teachingmaterials/{ident}/resources/"):
        raise ValueError("Resource evidence belongs to another textbook")
    if not isinstance(tree, list) or not isinstance(resources, list):
        raise ValueError("Tree and resource evidence must be lists")
    nodes, leaves = set(), []

    def walk(rows, parents=()):
        for node in rows:
            key, title = node["id"], node["title"]
            if (not key or key in nodes or not title
                    or node.get("tree_id") != ident):
                raise ValueError("Invalid, duplicate or foreign curriculum node")
            nodes.add(key)
            path = (*parents, title)
            if node.get("child_nodes"):
                walk(node["child_nodes"], path)
            else:
                leaves.append({"id": key, "title": title, "path": " / ".join(path),
                               "resourceRefs": []})

    walk(tree)
    if not leaves:
        raise ValueError("Textbook evidence contains no curriculum leaves")
    by_node = {row["id"]: row for row in leaves}
    seen, rejected = set(), []
    for resource in resources:
        key = resource["id"]
        if not key or key in seen:
            raise ValueError("Duplicate textbook resource")
        seen.add(key)
        relations = resource.get("relations") or {}
        related = (relations.get("course_resource") or []) + (
            relations.get("national_course_resource") or [])
        if resource.get("status") != "ONLINE" or not any(
                item.get("resource_type_code") == "micro_lesson_video" for item in related):
            continue
        if ident not in resource.get("teachmeterial_ids", []):
            raise ValueError("Foreign textbook video resource")
        chapters = list(dict.fromkeys(resource.get("chapter_ids", [])))
        foreign = [chapter for chapter in chapters if chapter not in nodes]
        if foreign:
            rejected.append({"id": key, "reason": "foreign-curriculum-node",
                             "chapterIds": chapters, "foreignChapterIds": foreign})
            continue
        for chapter in chapters:
            if chapter in by_node:
                by_node[chapter]["resourceRefs"].append(
                    {"course": course["id"], "lesson": key})
    return {
        "id": course["id"],
        **{key: course[key] for key in ("title", "grade", "subject", "edition", "term")},
        "scope": "National reference, not evidence of local adoption or current academic year",
        "courseIds": [course["id"]], "evidenceUrl": tree_url,
        "evidenceSha256": hashes["tree"],
        "resourceEvidenceUrl": resources_url,
        "resourceEvidenceSha256": hashes["resources"],
        "denominator": "Official tree leaf nodes, not school timetable periods",
        "rejectedResources": rejected,
        "lessons": leaves,
    }


def record_bundle(course, tree, tree_url, tree_hash, manifest_url, manifest_hash,
                  manifest, shards):
    """Require every advertised shard before replacing a textbook denominator."""
    ident = course["id"].removeprefix("smartedu:")
    expected = (f"/zxx/ndrs/national_lesson/teachingmaterials/{ident}"
                "/resources/parts.json")
    parsed = urllib.parse.urlsplit(manifest_url)
    if (parsed.scheme != "https"
            or parsed.hostname not in ("s-file-1.ykt.cbern.com.cn", "s-file-2.ykt.cbern.com.cn")
            or parsed.path != expected or parsed.query or parsed.fragment
            or parsed.username or parsed.password):
        raise ValueError("Official textbook shard manifest required")
    if (not isinstance(manifest, list) or not manifest
            or any(not isinstance(url, str) for url in manifest)
            or len(set(manifest)) != len(manifest)
            or [shard["url"] for shard in shards] != manifest):
        raise ValueError("Complete ordered textbook shard evidence required")
    merged, seen, evidence = None, set(), []
    for shard in shards:
        rows = shard["resources"]
        book = record(course, tree, rows, tree_url, shard["url"],
                      {"tree": tree_hash, "resources": shard["sha256"]})
        keys = {row["id"] for row in rows}
        if keys & seen:
            raise ValueError("Duplicate textbook resource across shards")
        seen.update(keys)
        evidence.append({"url": shard["url"], "sha256": shard["sha256"],
                         "resources": len(rows)})
        if merged is None:
            merged = book
        else:
            merged["rejectedResources"].extend(book["rejectedResources"])
            for target, source in zip(merged["lessons"], book["lessons"]):
                target["resourceRefs"].extend(source["resourceRefs"])
    merged.pop("resourceEvidenceUrl")
    merged.pop("resourceEvidenceSha256")
    merged["resourceManifestUrl"] = manifest_url
    merged["resourceManifestSha256"] = manifest_hash
    merged["resourceEvidence"] = evidence
    return merged


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", required=True, type=Path)
    parser.add_argument("--course-id", required=True)
    parser.add_argument("--tree", required=True, type=Path)
    parser.add_argument("--resources", required=True, type=Path)
    parser.add_argument("--tree-url", required=True)
    parser.add_argument("--resources-url", required=True)
    parser.add_argument("--baseline", required=True, type=Path)
    args = parser.parse_args()
    index = json.loads(args.index.read_text(encoding="utf-8-sig"))
    course = next(row for row in index["courses"] if row["id"] == args.course_id)
    tree, resources = args.tree.read_bytes(), args.resources.read_bytes()
    book = record(course, json.loads(tree.decode("utf-8-sig")),
                  json.loads(resources.decode("utf-8-sig")),
                  args.tree_url, args.resources_url,
                  {"tree": hashlib.sha256(tree).hexdigest(),
                   "resources": hashlib.sha256(resources).hexdigest()})
    baseline = json.loads(args.baseline.read_text(encoding="utf-8-sig"))
    baseline["textbooks"] = [row for row in baseline["textbooks"] if row["id"] != book["id"]]
    baseline["textbooks"].append(book)
    atomic(args.baseline, baseline)
    print(json.dumps({"textbook": book["id"], "expectedNodes": len(book["lessons"]),
                      "nodesWithResources": sum(bool(row["resourceRefs"]) for row in book["lessons"]),
                      "resourceAssociations": sum(len(row["resourceRefs"]) for row in book["lessons"])},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
