# Failure modes: the first visit to a nation (NF)

A nation's page holds the nation in its HTML (`docs/FAILURE_MODES_SITE_SPEED.md`, OP), if the API gives it within 0.2 s of the start of
the page's making (OP-4). On 26 December 2026 the read API took 0.14 to 1.13 s for a nation it did not keep (14 nations, half of them over
0.45 s, 12 of the 14 over 0.2 s), and the first page of five nations out of five came without the nation. That page is then given
to everyone for five minutes, and to one more visitor after them.

A page made with nothing to fall back on now waits up to 1.2 s, counted from the start of its reads, for the nation alone. Code:
`readBeside` (`dashboard/frontend/src/server/page-read.js`, `bareMs`), `NATION_READ` (`directory-bootstrap.js`). Tests:
`tests/listing-first-read.test.mjs`.

- **NF-1. The first visit.** The API answers in 0.45 s: the page comes a quarter of a second later, with the nation.
- **NF-2. An answer is kept.** It stands in after 0.2 s, as before: the longer wait is only for a page that would have nothing to show.
- **NF-3. The API refuses at once.** Nothing more is waited for, and the page is made as before.
- **NF-4. The API is slower than 1.2 s, or down without answering.** The page comes without the nation, a second later than before: none
  of the 14 nations read. The page's other reads have 1.6 s (KP-8): this wait ends before them and never cuts them. At 0.9 s, a nation
  that takes 1.13 s came without its content and 0.7 s late; at 1.2 s it comes with it.
- **NF-5. A league's page, the clubs' list.** Their waits are unchanged (0.2 and 0.3 s): three first visits to a league out of three came
  with their table.
- **NF-6. The end of a match.** Nothing is kept longer, at the API, at the distribution or by the hosting: a nation's page is as old as
  before, and says until when it may be shown (OP-8).
