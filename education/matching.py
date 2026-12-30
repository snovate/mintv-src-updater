"""Evidence-backed lesson associations and explicitly reviewed media alternatives."""
import datetime as dt
import urllib.parse
import re


def https_evidence(value):
    if not isinstance(value, str):
        return False
    try:
        parsed = urllib.parse.urlsplit(value)
        return (parsed.scheme == "https" and bool(parsed.hostname)
                and not parsed.username and not parsed.password
                and not any(re.search(r"token|auth|secret|password|signature|cookie", key, re.I)
                            for key, _ in urllib.parse.parse_qsl(parsed.query)))
    except ValueError:
        return False


def media_identity(media):
    if media.get("resolver") and media.get("resourceId"):
        return ("resolver", media["resolver"], media["resourceId"])
    return ("url", media["url"])


def merge_reviewed_media(courses, documents, mappings=None, reference=None):
    """Share only fresh, already-verified media across explicitly reviewed lessons."""
    reference = reference or dt.datetime.now(dt.timezone.utc)
    report = associate(courses, documents, mappings)
    lessons = {(course["id"], lesson["id"]): lesson
               for course in courses for lesson in documents.get(course["id"], [])}

    def fresh(media):
        from media import protected, restricted
        if not isinstance(media, dict) or protected(media) or restricted(media):
            return False
        if media.get("verification") != "bounded-video-frame":
            return False
        try:
            checked = dt.datetime.fromisoformat(media["checkedAt"].replace("Z", "+00:00"))
            expires = dt.datetime.fromisoformat(media["validUntil"].replace("Z", "+00:00"))
            return (checked.tzinfo is not None and expires.tzinfo is not None
                    and checked <= reference < expires)
        except (KeyError, TypeError, ValueError, AttributeError):
            return False

    originals = {key: {media_identity(media): media for media in lesson.get("media", [])
                       if not media.get("reviewedAlternative") and fresh(media)}
                 for key, lesson in lessons.items()}
    combined = {key: dict(media) for key, media in originals.items()}
    for group in report["reviewedAssociations"]:
        members = [(member["course"], member["lesson"]) for member in group["members"]]
        available = {}
        for key in members:
            for identity, media in originals[key].items():
                available.setdefault(identity, (key, media))
        for key in members:
            for identity, (source, media) in available.items():
                if identity not in combined[key]:
                    combined[key][identity] = {**media, "reviewedAlternative": {
                        "course": source[0], "lesson": source[1],
                        "evidenceUrl": group["evidenceUrl"]}}
    merged = 0
    changed = set()
    for key, lesson in lessons.items():
        before = lesson.get("media", [])
        # Unmapped native routes remain untouched; prior alternatives must be re-authorized.
        if not any(media.get("reviewedAlternative") for media in before) and all(
                identity in originals[key] for identity in combined[key]):
            continue
        after = sorted(combined[key].values(),
                       key=lambda media: (media.get("latencyMs", 0),
                                          -media.get("width", 0) * media.get("height", 0)))[:8]
        merged += sum(bool(media.get("reviewedAlternative")) for media in after)
        if after != before:
            changed.add(key[0])
            lesson["media"] = after
            lesson["status"] = "available" if after else "unavailable"
            lesson["diagnosticCode"] = "verified" if after else "verification-expired"
            lesson["reason"] = "" if after else "Reviewed alternative no longer authorized or verified"
    return {"mergedMediaReferences": merged, "changedCourses": sorted(changed), **report}


def associate(courses, documents, mappings=None):
    indexed = {course["id"]: course for course in courses}
    lessons = {}
    media_groups = {}
    for course in courses:
        for lesson in documents.get(course["id"], []):
            key = (course["id"], lesson["id"])
            lessons[key] = lesson
            for identity in {media_identity(m) for m in lesson.get("media", [])}:
                media_groups.setdefault(identity, set()).add(key)
    groups = []
    seen = set()
    for members in media_groups.values():
        members = tuple(sorted(members))
        if len(members) < 2 or members in seen:
            continue
        seen.add(members)
        groups.append({"basis": "identical-media-identity",
                       "members": [{"course": c, "lesson": l} for c, l in members],
                       "claim": "same-media-not-textbook-equivalence"})
    reviewed, rejected = [], []
    for position, mapping in enumerate(mappings or []):
        try:
            if not https_evidence(mapping.get("evidenceUrl")) or not str(
                    mapping.get("evidenceNote", "")).strip():
                raise ValueError("Reviewed match requires HTTPS evidence and a note")
            members = mapping.get("members", [])
            if not isinstance(members, list) or len(members) < 2:
                raise ValueError("Reviewed match requires at least two lesson references")
            keys = [(m["course"], m["lesson"]) for m in members]
            if len(set(keys)) != len(keys) or any(key not in lessons for key in keys):
                raise ValueError("Reviewed match references duplicate or missing lessons")
            for field in ("grade", "subject", "edition", "term"):
                values = {indexed[c].get(field, "") for c, _ in keys}
                if len(values) != 1 or not next(iter(values)) or any(
                        value.startswith("未标注") for value in values):
                    raise ValueError("Reviewed match requires consistent explicit " + field)
            for field in ("volume", "module", "schoolYear"):
                values = {str(indexed[c].get(field) or "").strip() for c, _ in keys}
                explicit = {value for value in values if value and not value.startswith("未标注")}
                if explicit and (len(explicit) != 1 or values != explicit):
                    raise ValueError("Reviewed match requires consistent explicit " + field)
            reviewed.append({"basis": "reviewed-evidence", "members": members,
                             "evidenceUrl": mapping["evidenceUrl"],
                             "evidenceNote": mapping["evidenceNote"]})
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            rejected.append({"mapping": position, "reason": str(error)})
    groups.sort(key=lambda group: [(m["course"], m["lesson"]) for m in group["members"]])
    return {"mediaAssociations": groups, "reviewedAssociations": reviewed,
            "rejectedMappings": rejected,
            "policy": "No inferred textbook adoption or title-only merge; "
                      "media alternatives require reviewed evidence and fresh verification"}
