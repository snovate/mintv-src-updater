# Education catalog

Independent of VOD, television and live collection.

Run `python education/update.py` from the repository root. Python >=3.9 and
ffmpeg/ffprobe on PATH are required for video verification.
On Windows `education/run-update.bat` checks these prerequisites.

The `education.yml` workflow performs tests, installs media tools, collects every
two hours and commits only `output/education/`.

`sources.json` accepts explicit course records, public JSON course feeds and the
advertised Smart Education metadata. The metadata endpoint is not itself a video
service: unavailable or absent media is never fabricated or marked playable.

Each course requires id/title/grade/subject/edition/term and a lessons array or
lessonsSource. Each lesson requires id/title; candidates contain public HTTP(S)
url, optional label, allowed request headers and expiresAt.
Region assignments require mappingEvidence. Explicit academic years require
yearEvidence. Never infer these values from collection time.

Output:
- education.json: flat education-index and course rows with lessonsUrl/counts.
- directory.json: server-built province/city/district/year/grade/subject/term/course/unit tree.
- lessons/*.json: education-lessons and lesson rows with media/status/reason.
- status.json and coverage.json: collection outcome and real coverage.
- catalog-state.json/discovery-state.json: accumulated batches and revisions.
- education.previous.json: previous published snapshot.

A failed source batch cannot replace the published catalog. A zero-playable
batch can publish verified course metadata and unavailable lesson reasons with
`status.json` set to `ready-no-playable`; it never publishes an unverified URL.

Public media undergoes bounded Range/HLS inspection and local short-frame decode.
This is not a sustained playback or device codec guarantee. No login, access
restriction or protected-media decryption is bypassed. Expiring media still
requires timely refresh; the static catalog is not an online signature resolver.

Tests: `python -m unittest discover -s education -p "test_*.py" -v`.
