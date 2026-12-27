# Failure modes: the read API and a base that says nothing

27 December 2026. Tests: `backend/api/test/db.test.mjs` (SB-1 to SB-4).

The base cuts a statement after 8 s (`statement_timeout`), but only a base that answers can cut anything. When its machine is replaced or a route is lost, a connection being opened, or one kept while the function's copy slept, gets no word back. The read then waited until Lambda killed the copy, 25 s after the request: no answer, no line in the function's own log, one of the 32 copies held all that time.

**The rule.** The reader stops waiting by itself. A connection has as long as a statement (8 s). An answer has 2 s more than that, so that a slow statement is still cut by the base, which then keeps the connection usable. The request answers 503 with its line in the log.

| # | What could go wrong | What must happen |
|---|---|---|
| SB-1 | The base takes the connection and never answers it | given up after 8 s, asked once: a second try would double the wait |
| SB-2 | A kept connection has gone silent | given up after 10 s, the connection is dropped, and the next read opens its own |
| SB-3 | A statement waits behind another on the copy's only connection | it is not cut: the limit is set on the client, not on the pool, whose own limit counts that wait too |
| SB-4 | The same for a statement with planner settings, sent in one trip with its transaction | the same limit, the whole connection dropped |
| SB-5 | A statement longer than 8 s | the base's own refusal (57014) at 8.0 s, as before |
| SB-6 | The base refuses the connection, or closed it during the sleep | as before: 503 at once, or sent once more on another connection |
| SB-7 | A connection that takes between 8 and 25 s to open | it used to be answered late; it is now a 503 |
