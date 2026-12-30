# Failure modes: a figure the source never measured, stored as 0

Written with the code (30 December 2026). Tests: `backend/tests/test_panna_unmeasured.py`.

PannaData joins the minutes of the line-ups to what it counts in the events of a match, then writes 0 where the second is missing. A match it has no
events for therefore gives every player 0 xG, 0 xA and 0 for every other advanced figure. Since the season 2021/2022 its file has 1,264 of them: 257 of
the 740 played in the three European cups this season, 280 of 961 the season before, 161 of 769 before that, and African and Asian cup ties. 91 of the
1,264, all of August 2023, have the xG of their goals alone. The import stored these zeros as measures. A club's average, a player's xG per 90 minutes,
the expected points, the form and the attack and defence of the forecasts all counted them.

**The rule.** Nobody plays football without a pass. A match whose players tried fewer passes than they are was not measured, and its advanced figures are
missing. In the source's file of 28 December (89,148 matches), the 3,380 matches found this way have 0.23 pass a player at most. Since 2021, every other
match has at least 12.3. No list of cups or of seasons is involved.

## A. The import (`backend/vega/panna/unmeasured.py`, `ingest.load_xmetrics`)

- **A1.** A real 0 that goes missing. A side without a shot, a player who did not shoot, a whole 0-0 without an attempt: all have passes, and keep their 0.
- **A2.** The players of one match are in two batches of the file, which is sorted by minutes. The evidence is read first, on the whole file (0.5 s).
- **A3.** The row disappears with its figures. It stays, empty: a match of an earlier season without one would be read again every night.
- **A4.** The goals' own xG stand for the team's. The import completes a team's xG from its shots. Of a match known by its goals, no shot has an xG, in
  the source's file as in the base (the 76 matches of August 2023 found on the site: 263 shots, no xG), so there is nothing to complete it with. Where
  every shot is known with its xG although no pass was counted, as for three matches of 1 December 2024, the teams' xG still comes from them.
- **A5.** The source measures the match later: its figures come in, as before, while the match is one of those read again each night, or when the whole
  season is loaded again.
- **A6.** A match the main provider covers keeps that provider's figures, its zeros included.
- **A7.** The file loses a column the evidence is read in. It is refused before anything is written, as the other files are
  (`MISSING_REQUIRED_COLUMNS`): its zeros would be measures again, and would stay, since a figure that is missing never takes the place of one the base
  has. The other files still load, but until the column is back each night ends « partial », and the repairs that follow the import wait. A match whose
  passes are missing, without even a 0, proves nothing, and nothing changes for it.

## B. The rows written before (`306_unmeasured_figures.sql`)

- **B1.** The base holds only the players it knows, sometimes one or two a match. The evidence is asked of those who stayed 45 minutes: it finds the
  import's 3,380 matches when every player is known, 3,351 when three of those who played are, 2,639 when one is. It then takes 0, 1 and 42 of the
  85,768 measured matches. Of 31 of the 232 African ties at 0-0 on the site, the base knows no player. There the teams tell it (XG-10): both at 0, no
  count of their shots that says there were none, and no pass known. In the source's file, no measured match has 0 xG for all its players. The base alone
  could not tell a measured match of which it only knows a substitute without a pass. There is none: the 241 African and Asian ties at 0-0 on the site
  were read one by one in the source's file, and none was measured.
- **B2.** The repaired rows differ from those the import would write today: a test compares the two, table by table.
- **B3.** A match the main provider covers loses that provider's figures. They stay. So does a 0 of PannaData that filled one it left out: nothing tells
  it from the provider's own. In the last three seasons that is three matches, all of the Premier League on 1 December 2024. One shows it: Everton at
  Manchester United reads 0.58 xG, and 0.00 without penalties.
- **B4.** What was calculated from them stays. Both clubs' and every player's season are asked again, as the import asks them, never the whole edition:
  the table of an old one can hold clubs whose matches are gone. The match's version moves, so the pages kept ready are read again.
- **B5.** A second run writes nothing: a repaired match has neither minutes, passes nor xG left. One the main provider covers can be found again by its
  teams' zeros, and has nothing left to take away.
- **B6.** The worker writes the same rows. The migration carries neither mark, so the Deploy stops it first.

## C. What follows

- **C1.** A player's xG is ranked when it is known on every match he played (`docs/calculs/05-joueurs/02-centiles-et-cohortes.md`). A player with an
  unmeasured match keeps his xG per 90 minutes, now right, and loses its rank.
- **C2.** The forecasts read a match without xG by its goals, as they always did for such a match. The measured effect is in the pull request.
- **C3.** « No shot, so an xG of 0. » In a match known by its goals, the man who set one up comes with 0 shot and 1 touch in 90 minutes.
  `api.player_appearances` gives a player without a shot his 0 only where the match has an xG. `agg.performance_values`, the peers a performance is ranked
  among, gave it everywhere; it now asks the same. The peers of the seasons repaired are counted again with the rest. Those of a past edition without any
  xG (25 last season) are at its next calculation: until then, a rank over every league stays a few points of a hundred too high, as it is
  today: 4 at most on the matches read, for a player just above 0.
  With this rule in the base and not yet in `dashboard/shared/player-profile.js` (pull request 981), his card would read 0.00 xG, ranked last: that
  request goes first.
- **C4.** Not covered: on some of these matches the source also gives shots and touches equal to the goals (`load_player_stats`).
- **C5.** Not covered: a player's table by half. `api.player_half_totals` (129) counts a half without a shot at 0 xG even where the match has none, and
  leaves out the halves with a shot. In a competition with statistics by half and no xG, it would so be made of his halves without a shot alone.
