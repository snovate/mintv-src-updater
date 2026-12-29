"""Use measured public-media gaps without guessing curriculum assignments."""
from collections import deque

from classification import applicable_grades


def select_batch(pairs, attempts, batch, coverage=None):
    coverage = coverage or {}
    grades = coverage.get("grades") or {}
    gaps = {}
    for gap in coverage.get("gaps") or []:
        if gap.get("course"):
            gaps[gap["course"]] = gaps.get(gap["course"], 0) + 1

    def grade(pair):
        tags = pair[1]
        names = applicable_grades({"grade": tags.get("zxxnj", "")})
        return names[0] if len(names) == 1 else tags.get("zxxnj") or tags.get("zxxxd", "")

    def priority(pair):
        ident = pair[0]["id"]
        # Expiring successful routes retain priority. Untouched records then
        # precede failures, even where the failed record has more missing nodes.
        return (attempts.get(ident, 0), -gaps.get("smartedu:" + ident, 0))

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
