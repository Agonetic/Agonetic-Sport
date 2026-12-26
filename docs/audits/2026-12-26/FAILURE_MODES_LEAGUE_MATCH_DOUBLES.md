# Failure modes: a league match held twice

Measured on the public API on 26 December 2026: 145 competitions, 703 editions since 2021/22, 123,488 matches. A meeting is
one host and one guest in one edition. Code: `backend/vega/panna/fixture_doubles.py`. Tests: `backend/tests/test_league_match_doubles.py`.

## What is held twice

| Where | Pairs | What the two rows are |
|---|---|---|
| Saudi Pro League 2026/27 | 81 | the first date and the new one: 36 played + postponed, 18 to come + postponed, 27 to come twice |
| Liga Profesional 2026 | 4 | played + postponed, 3 to 10 days apart; in three the postponed row is dated after the match |
| Liga Profesional, Liga MX, MLS 2026 | 1 each | the same final from PitchAPI and from Opta, both played, both with their statistics |

No earlier season has any. What looks like one there is not: a match abandoned or awarded, then played again (both rows say
so), a league where each club receives the other twice, a friendly played twice in three days.

## Why

1. **Two sources, a play-off.** Opta's match comes when PitchAPI's has not its two clubs yet, or another day. Opta's gets a row.
   PitchAPI's then takes the same clubs and day: `Store.save_matches` and `reconcile_matches` see it and only queue a review
   (PN-109). Nobody reads the queue. The audit of 5 December already named Toluca – Cruz Azul.
2. **One source, a new date.** The league moved rounds 13 to 21 (81 matches, 26 November to 30 January, spl.com.sa).
   PitchAPI gave each a new key. `save_matches` joins a new key to a stored match two days away at most: the 81 entered beside.
3. **The repair exists and is run by hand.** Run on these cases, `--mode repair-entities`:
   - merges no new date in a league without a kind, and PitchAPI gives most of them none;
   - drops the whole league when the head-to-head of one former date was read (a week before the match), or when we published
     a forecast for it;
   - refuses a final as soon as one figure of the two sources differs, and when none does lists the goals of both: 6 for a 2–1.

## What must hold

- **LD-1** The same clubs, the same way round, the same edition, two days apart at most, scores that agree, one row Opta's
  alone and one PitchAPI's alone: one match. PitchAPI's row stays. Two candidates on either side: nothing.
- **LD-2** Both rows have events and shots. They are the same goals told twice: added up, a 2–1 shows six goals. What the row
  that stays has is kept whole; it takes only the families it lacks, and the blanks of the players it has.
- **LD-3** Opta's own tables, its key, the half-time score and the raw actions go to the row that stays.
- **LD-4** A postponed row and another of the same regular round: one match, whichever date comes first.
- **LD-5** Dates alone prove nothing. Since 2021, 370 pairs of results have the same host and guest within five weeks: split
  leagues, play-offs, best-of-three.
- **LD-6** Opta proves it: a PitchAPI row with a date and nothing else, beside the one row of that meeting Opta has, when Opta
  also has every other match of the two clubs from two weeks before the first date to the second. 45 days between the two at
  most; a match already played takes a postponed date only, 14 days after it at most. Of two dates to come, Opta may not have moved the match
  yet, and a wrong day is worse than two rows: the row to leave must have arrived a week before Opta's last calendar at least
  (`core.provider_ids.updated_at`, `ops.panna_sync_state.asset_updated_at`). Every import writes Opta's day on the row both
  sources share, so the day that stays is Opta's own.
  - Not the number of the rows: a first version asked for the row that stays to be the last to arrive. One calendar can bring
    both dates, and in Saudi Arabia the row to leave has the higher number in all 27 pairs.
  - Not a shared kick-off: the 27 former dates share theirs with the whole round, and the others have one of their own. A round
    just put off « time to be confirmed » looks the same.
- **LD-7** A postponed match with no new date yet, in a league where clubs meet twice at home (Croatia, 5 December): the second
  meeting, in May, is another match. Opta has both. Nothing moves.
- **LD-8** A league that splits (A-League: 24 pairs meet twice at home), or a play-off PitchAPI enters before Opta: nothing. A
  first version read « every club receives every other once » and would have taken out the 24 matches of the A-League. What
  looks alike without proof is reported (`unsure`) and left.
- **LD-9** A best-of-three: two rows, one round, one host. Not a postponed match: a knock-out round is never read by LD-4.
- **LD-10** Two different scores, a result on each date, an abandoned match and its replay, two friendlies: nothing.
- **LD-11** The row to leave holds a fact of a match played, a review, an attestation: it stays, and the pair is reported.
- **LD-12** Our own calculations about the row to leave (forecast, probable eleven, head-to-head, Elo, prepared figures) hold
  nothing. The forecast published for a match that was played goes to the row that stays when it has none.
- **LD-13** The former address opens the row that stays. The provider's former key leads there too, so the next calendar does
  not create the row again.
- **LD-14** One pair refused does not stop the others.
- **LD-15** Every night, after Opta's import and not inside it: the import forbids its session to move a key
  (`vega.native_identity_batch`, migration 247). The keys moved follow a recorded address, so the next import finds none lost.
  An error is counted, and the import's own work stays. Without the calculator's access nothing is merged, and the result says so. A second night writes nothing. `--mode repair-fixture-doubles --dry-run` gives the same pairs and writes nothing.
- **LD-16** Cups read from public files (`cup_key`) and archives are not touched: they have their own rules (section E of
  `docs/audits/2026-12-25/FAILURE_MODES_FROZEN_CUPS.md`).

- **LD-17** More than 120 rows to leave in one run (88 the first time): the reading is wrong, or a provider changed its keys.
  Nothing goes, the import counts an error and its alarm rings. The owner reads the list, then `--at-most` says how many.
- **LD-18** `V2_FIXTURE_DOUBLES=off` in the task's environment leaves the step out and keeps the import.

## In service

`vega-v2-panna-daily` starts the import at 22:00 UTC (`vega-v2-panna-sync`); this step is its last. Its line, in the stream
`panna-sync`: `{"event": "fixture_doubles", "status": …, "found": …, "merged": …, "leagues": {…}, "held": […], "unsure": […]}`.

## Not a match held twice

- **Slovenian Cup, 26 August.** Zarica Kranj – Tržič (not played) and Sava Kranj – Tržič (9–1); Gorica – Tolmin (cancelled) and
  Renče – Tolmin (0–2). Two different hosts each time: Opta's drawn tie, then the one played.
- **Liga Portugal 2, Chaves – FC Porto B.** The public files moved it from 14 to 15 December. The former row was held by our own
  calculations: #763 lets it go at the next read. Checked on a local base; its address then opens nothing.

## Known limit

Where Opta has no calendar, a match moved more than two days shows on both dates until its round is known, at the latest once
it is played (LD-4). Nothing says so on the page.

Seen from outside, on 26 December: before a match day only Opta gives a stadium. The 81 Saudi rows and the 4 Argentine ones
that stay have one; none of the 85 that leave has. The four Croatian rows and the A-League's 48 all have theirs.
