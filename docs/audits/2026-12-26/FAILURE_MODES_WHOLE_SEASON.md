# A cup's season in one read

The Champions League, the Europa League, the Conference League and the World Cup read their season's matches fifty at a time, each page waiting for the cursor of the one before: `cupWorkerSnapshot` (`services/cup-worker-client.js`) names no manifest, and `completeFixtures` (`services/fixture-pages.js`) asked `/api/fixtures/season`, the whole season in one answer, only when a manifest said that the API serves it. Real seasons, 26 December 2026: 5 reads one after the other for the Champions League in progress (224 matches), 6 for its season 2025/2026 (281), 9 for the Conference League's (426), 3 for the World Cup. The leagues already had one read. A reader without a manifest now asks for the whole season first.

- **WS-1. The chain stays.** One read of `/api/fixtures/season`, without `generation`; no page after it. The matches, their order, their rounds and their links are those of the pages.
- **WS-2. An API without this read, or a season it refuses** (400, 404, 405, 413 over 1,000 matches or 4 MB, 501): the pages, whole, as before.
- **WS-3. The base cannot give the season at once** (500, 503): the pages, as before, by twenty-five at once: what the pages already do after a first one that the API could not give. A refusal for too many requests is not asked again another way: the edge has just said that it is busy.
- **WS-4. Nothing answers.** The edition saved in the site's own storage stands, as before.
- **WS-5. An answer that is not a season** is refused, not shown as an empty one.
- **WS-6. The reader leaves** while the season is on its way: nothing more is asked.
- **WS-7. Two publications in one list.** Impossible in one answer: one statement reads it. The 409 of a stale cursor concerns the pages alone, and they keep it. The read is not pinned to the manifest's publication, because the pages were not either: pinned, a cup opened just after a publication would have been refused where it is shown today.
- **WS-8. An older answer at the edge.** Same life as the pages' (120 s), same validator.
- **WS-9. An API in trouble is asked more than before.** Down (503), it gets two reads of the fixtures from a page, as before: the season, then one small page. Three before this rule. When one read in ten fails, 1.9 reads an opening where there were 7.9, and the season is shown 90 times in 100 where it was 66 (400 openings simulated, 281 matches).
- **WS-10. The edge has no room** (429, or 503 with a delay): nothing is asked another way.
- **WS-11. A long season on a slow phone.** The longest season of the catalogue, a cup of 791 matches, is 425 KB of text, 23 KB on the line, 76 ms of the API's time against 28 ms for a page of fifty (production, 26 December 2026). The cups read this way have 426 matches at most.

Test: `tests/cup-season-one-read.test.mjs`.
