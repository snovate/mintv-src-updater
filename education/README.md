# Education catalog

## Gap-job execution

Before SmartEdu collection, the publisher consumes the previous
`backfill-jobs.json`. `smartedu.backfillCoursesPerRun` defaults to four and
is clamped to 0..32; zero disables reopening. Completed SmartEdu courses
with scoped recollection jobs are reopened with cleared detail outcomes.
An identifier cursor rotates them, duplicate jobs consume one slot, and
untouched catalog records retain scheduling priority. Pending courses keep
their existing progress. `status.json` discovery includes `backfillExecution`
with reopened courses and unsupported source course IDs. Other providers
are not silently treated as executed jobs. Recollection does not imply
that a source now provides public media.

## Explicit JSON course mappings

`catalogs` accepts either existing unified-feed URL strings or mapping objects.
Objects require `url`, a lowercase source `id`, `coursesPath`, `fields`,
`lessonsPath`, `lessonFields` and `mediaPath`. Paths use dot-separated dictionary
keys, not expressions or executable code. Empty paths select the current value.
`fields` must explicitly map id/title/grade/subject/edition/term. Optional fields
include province/city/district/schoolYear/sourceUrl/cover/volume/module and
mappingEvidence/yearEvidence. `lessonFields` maps id/title and optionally
unit/sourceUrl. `mediaPath` selects an object or list containing explicitly
advertised media fields handled by the existing media extractor.

Source IDs namespace course IDs. Duplicate IDs and absent classification fail
the feed instead of guessing. Restricted records and protected lessons are
excluded. Requests use the existing bounded fetch path. These mappings feed
the normal publisher probe and do not mark media playable by themselves.
No new production provider mapping is configured merely by adding this API.

## Public resource discovery

The existing bounded HTML/XML discovery now also supports configured public
JSON catalogs, search endpoints and embedded application/json documents.
No JavaScript, downloaded code, browser session or login bypass is executed.
All JSON outputs remain discovery evidence, never qualified playable courses.

`jsonCatalogs` entries require an HTTPS/HTTP `url` on an explicit allowed host.
`itemsPath` selects a list using dot-separated object keys; `urlPath` selects
each row's link. Empty paths select the value itself. `split: ","` supports
official comma-separated shard indexes. `nextCatalog` applies another mapping
to discovered same-host shards, with a maximum of three child levels.
`urlPrefix` constructs public detail-page links from percent-encoded IDs,
not media URLs. The configured SmartEdu index uses its existing official
version endpoint and four advertised shards; dedicated collection is unchanged.

Optional `search` supplies `parameter` and explicit `terms` (maximum twelve).
Optional `pagination` supplies `parameter`, `start` and `maxPages`, or a
`nextPath` containing a public next-page link. Search and pagination share the
source's `maxPages` request budget with HTML/XML, including failed requests.
Production discovery also uses the existing fetch deadline facility with a
12-second total-read budget checked between chunks, plus the existing socket
timeout. This is not a hard wall-clock bound on DNS or an in-progress read.
Loops are deduplicated and foreign next-page hosts are not followed.
`embeddedJson` mappings read explicitly selected links from application/json
script elements. They do not evaluate JavaScript assignment expressions.

Reports include JSON/search page counts, restricted responses, pagination
truncation, request-budget exhaustion, discoveredCount and reportTruncated.
At most 2,000 distinct path-only links are retained and 500 are written;
linkLimitReached explicitly flags that bound. Queries are removed from reports.
Credential-bearing/signed links and explicitly restricted records are filtered.
An HTTP 200 or a public detail-page URL does not establish playable media.

```text
python education/discovery.py --report output/education/discovery-audit.json
```

This standalone command checks configured discovery sources without publishing
courses. The publisher continues to consume the same collect() interface.
Real generic search endpoints have not yet been qualified; search/pagination
are regression-tested capabilities, not evidence of expanded playable coverage.

SmartEdu detail collection persists per-course revision and per-lesson progress
in `discovery-state.json`. Failed details rotate behind untouched lessons.
Details with no public media or explicit access restrictions retain their
diagnostic outcome within that revision. Candidate-bearing details remain
eligible for rotation and re-resolution; no candidate URL is saved in progress.
Changed revisions
and expiring media invalidate the affected progress. Deferred lessons retain
only fresh, verified media from the same course revision. Reports distinguish
catalog candidates, public-detail candidates, missing explicit public media,
protected content, deferred requests and failures. This is collection progress,
not evidence of additional playable resources or textbook completeness.

## Nationwide source inventory

`source-registry.json` is the independently maintained source register.
It accounts for all 34 province-level framework regions, including explicit
unqualified-region reasons rather than fabricated platform addresses.
The inspected national portal navigation provides 31 province entrances plus
the Xinjiang Production and Construction Corps entrance. Six additional entries
identify national catalogs, textbooks and Wuhan resources. There are 38 source
entries in total. A national source is not evidence of local textbook adoption.

`source_registry.py` validates region completeness, unique IDs, HTTPS evidence,
credential-free URLs, access policy, known adapters and explicit source status.
It expands only the province routes evidenced in the official navigation.
Directory routes are not direct provincial course API addresses.

`sourceInventory.enabled` integrates inventory reporting into the existing
publisher. `maxSourcesPerRun` defaults to two one-page, depth-zero discovery
attempts, rotates using `source-inventory.json`, and is clamped to 0..8.
Structured SmartEdu/CCTV collectors and existing discovery seeds are preserved.
Results stay in `source-discovery.json`; they never become playable courses.
Inventory failure is isolated and reported through the existing failure path.

```text
python education/source_registry.py --report output/education/source-inventory.json
python education/source_registry.py --audit --report output/education/source-inventory-live.json
```

The first command validates/exports without network access. The second checks
all non-disabled public entrances using the publisher's destination validation,
size limit and socket timeout. It records reachability, not media availability.
Do not use its live report as the publisher's rotation-state file.
No credentials, downloaded scripts, authentication bypass or dynamic code
execution are introduced.

Local entrance audit: five reachable; 32 national-portal province/Corps routes
returned HTTP 403; one disabled archive skipped. This does not prove local
platforms are empty or courses unplayable. Hong Kong, Macao and Taiwan have
explicit inventory gaps, not false resource entries. Full nationwide resource
catalog qualification therefore remains outstanding even though inventory
configuration, validation, reporting and bounded publisher integration exist.

Expansion adds `publicDiscovery.sources` for bounded host-scoped public-page
discovery. `mode=discover` only reports links; opt-in `mode=collect` additionally
requires explicit course metadata and a lesson title rule. Nothing bypasses
access requirements. `coverage-audit.json` separates unique video identities,
lesson associations, official tree-node gaps and evidence-backed textbook
coverage. `textbook-baseline.json` now records the official tree of one
national-reference grade-seven mathematics upper-volume textbook:
54 leaf nodes, 42 with explicit video-resource associations (45 associations).
Its official tree and resource-shard hashes are retained. This is neither
Hubei adoption evidence nor complete multi-grade coverage. No node is considered
playable merely because it has an advertised resource association.
An empty baseline must never be presented as complete coverage.

`record_textbook.py` records explicitly downloaded official tree and resource
evidence against an existing course identity. It maps only the source's
`chapter_ids`, never title similarity, and validates textbook membership and
duplicate IDs. It preserves exact titles/paths and creates scoped `resourceRefs`.
Unassociated nodes remain in the denominator. It does not fetch or decrypt media,
assign a current academic year, or create regional adoption assignments.

```text
python education/record_textbook.py --index SNAPSHOT/education.json --course-id smartedu:BOOK_ID --tree TREE.json --resources RESOURCE_SHARD.json --tree-url OFFICIAL_TREE_URL --resources-url OFFICIAL_SHARD_URL --baseline education/textbook-baseline.json
```

The publisher retains a baseline book's expected nodes even when its course has
not been collected in the current catalog. Those nodes remain unmatched and the
course is reported in `absentBaselineCourses`; an absent course cannot shrink
the denominator or prevent unrelated education resources from being published.
Standalone coverage validation remains strict unless this explicit behavior is
requested.

`backfill-jobs.json` lists missing official curriculum nodes with their
course, grade, subject, edition, volume and public tree evidence URL. It is a
recollection queue, not a claim that another public source has been found.
SmartEdu detail batches read the previous coverage audit: expiring routes and
untouched records precede already attempted failures; within that constraint,
grades with fewer unique playable videos and courses with more missing nodes
receive priority. Round-robin allocation retains slots for other grades.
No new guessed media URL or regional assignment is produced by this scheduling.

Independent of VOD, television and live collection.

### Reproducible collection and independent publication

`python education/update.py` uses `education/pipeline.py`. Collector documents,
resume cursors, failure cooldowns and coverage reports live under
`runtime/education/collector`. Only `education.json`, `framework.json` and
content-addressed lesson/directory dependencies are promoted to
`output/education`. Dependencies are written first; the index is switched last.
A collection or validation failure keeps the previous public index. Old legacy
state is backed up once under `runtime/education/migration-backup` before the
public area is cleaned. A publication with no verified lessons still contains
the fixed browsing framework; textbook nodes never count as playable videos.

`python education/textbook_task.py --batch 32` enumerates official textbooks
directly from advertised version/shard URLs. It does not require a local
`education.json` or prebuilt textbook baseline. It validates official tree and
resource membership using `collect_textbooks.py` and `record_textbook.py`,
persists progress after each textbook, and writes
`runtime/education/audit/textbook-baseline.json`. Repeated runs cover remaining
books; `--refresh` requests bounded revalidation. A single bounded run is not
a complete nationwide audit. Changed revisions and older attempts receive
priority. Current metadata is re-enumerated every run. Annual audit snapshots
retain the latest snapshot in each of the five latest calendar years; their
year is a collection year, not an asserted textbook academic year.

In GitHub Actions, the independent `education-state` branch persists generated
runtime data across runs. Main retains code/configuration plus the client
publication required by the existing static-serving architecture. The state
branch is generated by workflow code, not manually uploaded from a developer
computer. Concurrent education updates use the existing shared workflow lock.
State restore failures stop the run instead of masquerading as a fresh start.
Manual workflow input `task=courses` updates playable resources; `task=textbooks`
updates only audit evidence. Scheduled runs publish courses first, then collect
a bounded audit batch. Full textbook enumeration is not a gate on course
publication. Do not use Actions cache as the sole durable state store.

The generated baseline is no longer a source-code input. Historical examples
below describe audit evidence, not a file required in the source directory.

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

Independent bounded playback acceptance (not part of publication):

Tail-index MP4 qualification: a missing `moov` atom in the bounded prefix is
reported as `sample-index-missing`, not proof that the full resource is broken.
Only candidates explicitly setting `allowFullFileProbe` may try a full-file
fallback (MP4 only, at most 128 MiB, 20-second transfer deadline checked between
reads with the existing six-second socket timeout). Decoding uses an automatically
removed seekable temporary file. A timeout or failed decode never establishes
playability. Three Wuhan archive candidates timed out in this fallback during
local qualification; the collector therefore remains disabled by default.

The optional, disabled-by-default `wuhanEducation` collector reads only week IDs advertised by
`https://sky.wuhaneduyun.cn/` and its public `sky-ajax` endpoint. `maxRequests`
bounds list requests (1-252); `weeks` restricts advertised weeks. It currently
queries the portal's default Jiang'an archive, not all Wuhan districts.
The publisher persists `wuhan-discovery-state.json`: bounded runs resume at the
next advertised week/grade pair, including after request failures. Removed weeks
reset safely to the first available pair. Reports include attempted catalog IDs
and the number left in that traversal; this is scheduling evidence, not proof of
media availability.
Reports distinguish instructional rows, explicit media candidates, web-only
rows and archive years. A player webpage is never a media candidate. Explicit
Chinese media paths are URL-encoded without guessing an address. Every candidate
still passes the existing public-address and video-frame checks before playback
publication. Archive timestamps do not establish the current school year or
current textbook adoption. The initial live qualification found 2020 material
and no newly verified playable media; do not claim increased coverage.

`lesson-matches.json` records exact namespaced resolver/media identities and
optional reviewed `lessonMappings`. Reviewed mappings require existing unique
course/lesson references, identical explicit grade/subject/edition/term, an HTTPS
evidence URL and an evidence note. Rejections are reported. These associations
never infer textbook equivalence from titles or change the client playback
path. Explicitly reviewed associations now share already verified public media
alternatives during publication, after ordinary expiry cleanup. Only media
with a valid checkedAt at or before the reference and a future validUntil may
be shared. Metadata-only, expired and future-dated verifications are excluded.
Lesson status, immutable lesson documents, course counts and playableUntil
are updated together. No mappings means no sharing. Automatic identical-media
associations alone do not authorize sharing.
Alternatives record their original course, lesson and review evidence. Each
publication rebuilds them from native verified routes; removing a mapping
revokes its alternatives even for retained metadata-only courses. Alternatives
are not used as native sources for other mappings or cached native probes.
At most eight routes are retained per merged lesson.
Textbook baselines reject duplicate book/lesson IDs, missing course references
and evidence URLs containing credentials. A syntactically valid evidence URL
alone does not establish that the document is reachable or the claim is true.

```text
python education/acceptance.py --index output/education/education.json --report output/education/playback-acceptance.json
```

This checks a bounded set of mathematics/physics/chemistry lessons per grade:
consecutive opening segments totalling at least twenty seconds (or the entire
short video), a middle segment and the final segment. Each sample is fetched
through the same public-destination checks and decoded locally. It never passes
an encrypted, live, byte-range or fMP4 playlist as supported. Missing grades and
failed samples remain explicit. This is segment-decode evidence, not sustained
Android playback, seek-control acceptance, or full textbook coverage.

For `cctv-public` entries, acceptance first invokes the same public HTTPS
resolver used by the Android education player. It accepts only an explicitly
returned HTTPS HLS address whose path contains the matching resource ID.
It does not manufacture CDN URLs or reuse an address from a different lesson.
The published address remains unchanged. This matters because a CDN address
verified on the publishing host can fail on the client network while the
official resolver returns a working address for that client.
The command returns exit code 1 if any grade fails or has no sample; a written
report alone must not be interpreted as a passing full-grade acceptance run.

Before using a downloaded snapshot as acceptance input, check local integrity:

```text
python education/baseline_audit.py --index output/education/education.json --reference-time 2026-12-17T23:59:59+08:00 --report baseline-integrity.json
```

Supply the actual reference time, including its timezone. The example is not a
permanent cutoff. A future-dated snapshot fails rather than silently changing
its timestamp. Missing or escaping lesson paths, malformed lesson documents and
duplicate IDs also fail. SHA-256 hashes identify exactly which local files were
examined. Readable course references and distinct lesson documents are separate
counts: multiple courses may reference the same document. Media association
counts describe the published snapshot only, not current playable media.
This command neither contacts providers nor certifies textbook completeness.

Coverage audits include `classificationCells`, grouped by explicit applicable
grade, subject, edition and volume. Counts describe published media associations,
not a new network playback test. Empty cells are not fabricated for unproven
textbook combinations.

Textbook baseline lessons may use scoped references:
`"resourceRefs": [{"course": "provider:book", "lesson": "lesson-id"}]`.
The referenced course must belong to the book's `courseIds`. Legacy
`resourceIds` are accepted only when each ID is unambiguous within those
courses; collisions fail instead of counting another course's media as a match.

Mapped public catalogs support bounded next-link pagination. Set
`pagination.nextPath` to the explicit JSON field containing the next public URL
and `pagination.maxPages` to a limit from 1 to 100. Relative links resolve
against the actual response URL. The initial URL host is allowed; additional
hosts must be explicitly listed in `allowedHosts`. Redirects and next links
outside that scope, duplicate course IDs across pages, pagination cycles and
invalid mappings are reported rather than treated as complete collection.
At most 10000 courses are collected. Successful earlier pages may proceed to
normal media verification after a later-page failure; `mappedCatalogs` reports
the incomplete run and the publisher records a collection failure.
Access and encryption flags apply at their own document/course/lesson node;
one protected sibling does not remove independent public lessons.
No new provider endpoint or textbook classification is inferred by this mapper.

SmartEdu gap recollection uses `smartedu.backfillCoursesPerRun` (default 4,
maximum 32; zero disables reopening). It reads the previous backfill jobs,
reopens completed SmartEdu course details with a persistent rotating cursor,
and leaves unfinished progress intact. Unsupported provider jobs are reported,
not marked executed. Reopened records do not precede untouched catalog records.
Published lessons without media also generate scoped jobs when their lesson,
course or advertised curriculum has a public HTTPS evidence URL. Resource-level
jobs reset only the requested SmartEdu lesson completion/outcome/attempt markers;
other lesson progress is preserved. Curriculum/textbook-level jobs retain
whole-course reopening. A generated job does not establish successful backfill.

Explicit school-year labels require consecutive `YYYY-YYYY` years and a public
HTTPS `yearEvidence` URL without credential parameters. Regional mapping
evidence uses the same HTTPS evidence validation. URL syntax is not proof of
actual textbook adoption and does not create missing documentary evidence.

## Directory mapping and bounded CCTV continuation

Explicit `courseMapping` works in `publicDiscovery.sources[].jsonCatalogs[]`
and `embeddedJson[]` (application/json script documents only). These use the
same mapped-catalog validation and publisher media qualification. Discovery
errors, truncated pagination and exhausted request/link budgets are propagated
to publication diagnostics. Registry entries may supply a `collector` object
with the documented discovery options; identities, seeds and host scope remain
owned by the registry entry.

For a separate course lesson directory, map the `lessonsSource` course field.
`remoteLessonsPath` selects its rows; `lessonFields` maps explicit id, title,
unit, sourceUrl, publishedAt, chapterIds, unitOrder and lessonOrder fields;
`mediaPath` selects explicit media candidates. Optional `lessonPagination`
contains `nextPath` and `maxPages` (1..100). Next links and redirects must stay
on the initial directory host. IDs must be unique across pages, with at most
5000 lessons. A cyclic, truncated or failed directory fails the course update
instead of replacing it with an apparently complete partial directory.
Relative directory/evidence links resolve against their actual response URL.
Canonical directories without a mapping retain their existing lesson metadata
and explicit probe policy. Media request validation is still performed by the
publisher; a successful mapping is not a successful media probe.

CCTV collection now retains `cctv-discovery-state.json` in education output.
`albumAttempts` and `catalogAttempts` rotate bounded album and teaching-page
selection instead of selecting the same initial records forever. Publication
retains earlier courses during bounded CCTV runs while rechecking their media
freshness. A failed album page records an error and does not discard other
directories. Official cloud-classroom HTML can advertise additional same-host
`/ykt/.../index.shtml` directories; years are never guessed from the clock.

Only explicitly returned HTTPS HLS and single-chapter full-video alternatives
are collected. Multi-chapter segments are not mislabeled as independent whole
lessons. Protected/login-required responses are excluded. Plain full-video
alternatives do not receive an HLS-specific runtime resolver.

Coverage classification cells distinguish grade, subject, edition, term,
volume and module. These implementation changes do not populate an empty
textbook baseline, verify Hubei textbook adoption, or establish full-grade
playable coverage.
