# The report's page and its images (/rapport): failure modes

- **RS-1. Seven answers, seven whole reads.** The page asks its report, then six images, and each read the season again: a club's was 1.5 MB, seven times. The report is made once and shared (`sharedReport`, src/server/report-data.js), and a club's season is read in its light form.
- **RS-2. A report that never changes.** The page has its report made each time, as before: a corrected grade shows at once. For its images it is kept one minute, by entity and season, thirty at most, in the process that made it. The CDN already keeps the report ten minutes and an image one hour.
- **RS-3. A failure shared by six images.** An outage or an unknown entity is not kept: the next request reads again. An image that was waiting for a read that fails makes its own, except after the API's time-out, so that nobody waits it twice.
- **RS-4. Another process.** An image served by a process that has not made the report reads it, as before.
- **RS-5. A report without one of its parts.** A ranking or a projection that fails leaves the report without it, and an image without it stays an hour in the CDN. Such a report goes to whoever was waiting for it and is not kept: the next image reads again, as before.
- **RS-6. The page asked again within the minute.** It reads again, and its images follow the new report.

Tests: `tests/report-shared.test.mjs`, and `backend/api/test/match-grade-precision.test.mjs` for a corrected grade.
