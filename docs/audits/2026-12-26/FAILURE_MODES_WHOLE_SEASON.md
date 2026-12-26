# A cup's season in one read

The Champions League, the Europa League, the Conference League and the World Cup read their season's matches fifty at a time, each page waiting for the cursor of the one before: `cupWorkerSnapshot` (`services/cup-worker-client.js`) names no manifest, and `completeFixtures` (`services/fixture-pages.js`) asked `/api/fixtures/season`, the whole season in one answer, only when a manifest said that the API serves it. Real seasons, 26 December 2026: 5 reads one after the other for the Champions League in progress (224 matches), 6 for its season 2025/2026 (281), 9 for the Conference League's (426), 3 for the World Cup. The leagues already had one read. A reader without a manifest now asks for the whole season first.

- **WS-1. The chain stays.** One read of `/api/fixtures/season`, without `generation`; no page after it. The matches, their order, their rounds and their links are those of the pages.
- **WS-2. An API without this read, or a season it refuses** (400, 404, 405, 413 over 1,000 matches or 4 MB, 501): the pages, whole, as before.
- **WS-3. The base cannot give the season at once** (500, 503): the pages, as before. A refusal for too many requests is not asked again another way: the edge has just said that it is busy.
- **WS-4. Nothing answers.** The edition saved in the site's own storage stands, as before.
- **WS-5. An answer that is not a season** is refused, not shown as an empty one.
- **WS-6. The reader leaves** while the season is on its way: nothing more is asked.
- **WS-7. Two publications in one list.** Impossible in one answer: one statement reads it. The 409 of a stale cursor concerns the pages alone, and they keep it. The read is not pinned to the manifest's publication, because the pages were not either: pinned, a cup opened just after a publication would have been refused where it is shown today.
- **WS-8. An older answer at the edge.** Same life as the pages' (120 s), same validator.

Test: `tests/cup-season-one-read.test.mjs`.
