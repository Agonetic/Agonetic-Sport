# One xG per match (`services/match-xg.js`, `services/measured-xg.js`, `tests/match-xg.test.mjs`, `tests/unmeasured-xg.test.mjs`)

Seen on 24 December 2026 on Arsenal – Real Madrid (2–4): 1.21 – 1.96 in the statistics, 1.38 – 2.36 « xG Vega » in the summary, 2.11 – 2.75 when the source's shots are added up.

The source publishes two measures, apart: one for teams and players, one for each shot. Vega has a third, for each shot. On 300 matches of 2026/2027 in six competitions, the source's shots foretell goals better than Vega's (log loss 0.249 against 0.279 on 8,731 shots), and better for each side's goals too (Poisson deviance 0.631, against 0.659 for the team figure and 0.717 for Vega's). See `docs/audits/2026-12-24/preuves/xg-age-css/README.md`.

The site keeps the source's: the team figure for a match's total, as in the calendar, the standings and the players' pages, and the source's own figure for each shot.

- **XG-1. Two totals for one match.** Every total of a whole match on its page is the team figure. The sum of the shots stands beside it, under its own name, only where a list or a curve adds the shots up and the two differ by more than 0.02.
- **XG-2. Two measures in one sum.** One shot without the source's figure, and the whole match is read on Vega's. The two are never spliced.
- **XG-3. The wrong name.** « xG » is the source's. « xG Vega » is written only where Vega's stands in for it.
- **XG-4. No team figure, or one flagged unreliable.** The total is then the sum of the shots.
- **XG-5. A team figure for a part of the match.** It covers the whole match: a half, a window or a filter adds its own shots.
- **XG-6. A headline that contradicts its table.** « Fewer shots, better chances » compares the totals the table shows.
- **XG-7. An own goal.** It has no xG and does not make a match incomplete.
- **XG-8. A view that waits for the wrong name.** Seen while this was written: « Occasions » asked for the match's statistics only where Vega's figures covered the shots, and would have gone from the page. It opens by its address, whichever measure reads the shots (`tests/e2e/match-xg.e2e.mjs`).
- **XG-9. A board that ends on another total.** « Tableau » plays the match again: while it plays, its xG is the sum of the shots so far. It ended on that sum, under the name « xG »: Tottenham – Bournemouth at 1.59 – 0.62, against 1.10 – 1.22 in the two tabs beside it. At full time it gives the match's xG, and the sum beside it as XG-1 says; while it plays, the sum has its own name wherever the match ends on another figure. In the same way « 56 % of the team's xG » was 0.90 of the shots' 1.59, and is 82 % of the team's 1.10. A share, a mean per possession or an xG without penalties is that of the total shown above it. Where the shots alone reach the team's figure, no share is given.
- **XG-10. A zero nobody measured.** For some matches, a third of the European ones of a season, the source writes 0 for both teams and every player, whatever the score. The model then makes a draw of them, `[0, 1, 0]`, which proves nothing; nor do the shots counted in some of them, one for each goal and no other. Averaged with the matches that were measured, those zeros gave Hibernian 1.16 xG a match instead of 1.45, and « xG 0–0 » to a 5–1. Such an xG is missing: `neverMeasured()` tells it, `measured()` takes it out of every answer of the API the site reads, `measuredFamily()` out of a match's own statistics, so that no page has to know. A new reader does the same.
  - A real zero is kept: one side alone at 0, beside a figure of the other, or a match whose shots were counted, at none.
  - A player's season figure is ranked only where every match he played gives it (`docs/calculs/05-joueurs/02-centiles-et-cohortes.md`): who played a match without an xG has no rank for his xG. He had one, made with those zeros.
  - Goals are not touched. In those matches the source names the scorers and the passers, and no one else: a player it gives no goal had none.
  - What the site cannot see: the source wrote the xG of 91 matches of August 2023 from their goals alone, and one of their teams at 0 did shoot. Only the import can tell them: it reads next to no pass in the whole match.
