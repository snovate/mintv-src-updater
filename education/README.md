# Education catalog

Expansion adds `publicDiscovery.sources` for bounded host-scoped public-page
discovery. `mode=discover` only reports links; opt-in `mode=collect` additionally
requires explicit course metadata and a lesson title rule. Nothing bypasses
access requirements. `coverage-audit.json` separates unique video identities,
lesson associations, official tree-node gaps and evidence-backed textbook
coverage. `textbook-baseline.json` is empty until reviewed evidence is available;
an empty baseline must never be presented as complete coverage.

`backfill-jobs.json` lists missing official curriculum nodes with their
course, grade, subject, edition, volume and public tree evidence URL. It is a
recollection queue, not a claim that another public source has been found.
SmartEdu detail batches read the previous coverage audit: expiring routes and
untouched records precede already attempted failures; within that constraint,
grades with fewer unique playable videos and courses with more missing nodes
receive priority. Round-robin allocation retains slots for other grades.
No new guessed media URL or regional assignment is produced by this scheduling.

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

Restricted candidate failures are retained for 24 hours in rejected-media.json.
Only access-restricted/protected failures receive this backoff; transient
network errors remain eligible for retry. A changed source revision or candidate
invalidates the matching rejection. Rejection entries store a digest and a
generic reason rather than the candidate URL or request headers. Explicitly
protected or authorization-required candidates never reach the media probe.

The Android education poster list excludes courses without verified playable
lessons. Geographic and academic filter options still use the full framework
and catalog. An empty playable list reports the matching metadata count rather
than presenting metadata-only records as playable courses.

`cctvEducation` enables an independent public teaching-video collector for the
CCTV education "同上一堂课" albums. The configured public pages include the
primary-school page and the middle/high-school page. Album and lesson lists are
paginated using their reported totals, with a full-page fallback when a total
is absent. Transient timeouts, rate limits and server errors receive at most
two short retries; authorization and other permanent HTTP errors are not
retried. The collector reads explicit public HLS fields, skips VIP entries and
applies the same publication probe as other sources.
Repeated lesson IDs across album pages are deduplicated before publication.
The publisher verifies at most four lessons concurrently and preserves their
original ordering; candidates within a lesson share that bounded worker.

`catalogPages` follows explicitly labelled teaching links in official education
catalog pages and reads their advertised `videotvCodes` album IDs. The configured
2024 cloud-classroom page supplements the older paginated directory.
`catalogDetails` bounds detail requests (default 48, maximum 100).
Optional `albumIds` filters already discovered albums for targeted verification;
it never creates an undiscovered album. Reports expose missing requested IDs,
catalog-detail truncation, album-count truncation and pagination truncation.

Collection is bounded by `maxAlbums` (default 64, hard limit 256),
`albumPages` (default 10, hard limit 20) and `lessonPages` (default 10, hard
limit 10; 20 lessons per page). These are historical teaching broadcasts;
original publication dates are preserved in `publishedAt`. No current academic
year, textbook edition, regional assignment or comprehensive syllabus coverage
is inferred. This collector does not import or modify the television pipeline.

Mixed-subject teaching albums are classified using each lesson's explicit
subject rather than requiring the album title to contain a subject. The
official "少儿美术课堂" album is also enumerated. Unclassified lessons are
not assigned a guessed subject or grade.

`smartedu.includeMetadata` enumerates all eligible textbook metadata in the
same run while keeping detail resolution bounded by `batchSize`. The current
configuration resolves up to 64 textbook detail records per scheduled run.
Metadata-only updates preserve existing resolved lesson documents; newly
enumerated metadata has zero playable lessons until media verification succeeds.
`discoveryStatus` distinguishes metadata-only records from collected details.
Coverage groups include textbook edition and term as well as geography, year,
grade and subject.

Previously verified public media is reused while its published `validUntil`
deadline remains more than five minutes away. A changed URL or expired media is
probed again. This avoids repeated probes of unchanged lessons while retaining
expiry refresh behavior.
