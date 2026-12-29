# Past matches without a result

On 28 December 2026 the base held 221 matches still to come whose day was more than two days past. Read in production, read-only, and beside Opta's list published on 27 December (270,774 lines).

| What they are | Matches | What is done |
|---|---|---|
| The result is in Opta's list, our import did not write it | 11 | fixed here (section 1) |
| End of the 2025/26 season in leagues Opta stopped following on 20 April 2026 (Azerbaijan, North Macedonia, Armenia, Malta, Kosovo, Gibraltar, Women's Super League) and a few cup ties | 125 | no source of ours has them; the site stops calling them "upcoming" (separate change) |
| Played from 21 to 25 December, not yet in Opta's list | about 45 | they come with the list |
| A cup tie replaced by another draw (Slovenian Cup, 26 August) | 1, and 1 cancelled | removed here (section 2) |
| Ties of public cup files, third matches of MLS play-offs that were not needed, a few isolated ones | the rest | as the second line |

## 1. A club held back lost its results

The import of the night of 20 December skipped 661 fixtures for want of a known club. The next one, the first under the protected registry (247), skipped 6,424, and 61 club keys went from linked to ignored. It has been so every night since.

An open question about any key holds back every club it names, and the sealed registry withholds for good the keys such a club had that day. `reconcile_teams` left these clubs out of its map, so every fixture of theirs was skipped: no result, no new match, no line-up, no statistic. In the clubs PitchAPI also covers nobody saw it.

1. A club that another key's open question names keeps its own key for its matches (`native_identity.undisputed_keys`). It is still no evidence for a new link.
2. A match that has its Opta key receives its result whatever is asked about its clubs: their sides are those of our row.
3. A row PitchAPI has too can be the other way round. One known club says which side is which; with none, the match is left alone.
4. A key that is itself in question opens no new match.
5. A club in quarantine, or claimed by two keys, stays out as before: its record may be two clubs.
6. The line-ups and statistics follow the same rule (`ingest._opta_team_map`).
7. A second run on the same list writes nothing.

## 2. A cup tie that was drawn again

Opta's list keeps the tie of the first draw beside the one played in its place: Zarica Kranj – Tržič, to come, beside Sava Kranj – Tržič 9–1; Gorica – Tolmin, cancelled, beside Renče – Tolmin 0–2.

8. In a country's cup, a tie to come or cancelled goes when, three days after its day, one of its clubs played another opponent that day in the same cup (`replaced_ties.py`). In the whole list these two are the only ones since 2021.
9. Never a friendly (a cancelled one is a fact, eight cases) nor a league match (it is played later).
10. The same two clubs that day: the tie was played, under another key. Not this rule.
11. A tie another source gives too, or that any other fact names, stays, and the log says what holds it.
12. The source keeps it in its list: the import does not create it again.
13. More than 20 in one night is a broken list: nothing goes and the import reports an error.
14. The list of the matches of a round names every match with a day (`agg.league_round_matches`): it holds nothing (`snapshot.LAPSING`), whatever the
    source that withdraws a match. On 28 December 2026 it kept both ties. The calculator takes the line of a match gone out of its list.
15. The keys of the ties that go are recorded as removed on purpose (`ops.identity_corrections`). Without it the import's own check finds a sealed
    Opta key missing and stops every import: on 28 December 2026 both ties went at 15:23 UTC, and the import of 22:00 UTC loaded nothing
    (`opta_keys_lost: 2`). Migration 287 records these two. Any other Opta key that goes with no command still stops the import.
16. A tie removed, then given another day by the source, does not come back: its key stays recorded as removed.

Tests: `backend/tests/test_panna_native_sync_e2e.py`, the whole import driven from its command.
