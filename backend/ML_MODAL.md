# Private model jobs in Agonetic-Sport

The vega-sport app runs in Modal production-1, environment main. It reads the published Agonetic-Sport fixture API and invokes the private vega-lem, vega-matchnet and vega-tacticrl functions. The worker has no database credentials. It writes private reports to vega-sport-private-reports and reads the vega-sport-inbox volume. The existing public forecast, publication ledger and account API remain unchanged.

## Automatic jobs

Every 15 minutes the worker processes up to eight pending inputs, checks the last three UTC dates for finished fixtures, and reconciles one historical match day on a rotating basis. A pending request is keyed by its input and release. A repeated submission returns the same ID. The worker checks the release, cutoff and supporting evidence again before scoring. A rejected request stays rejected. Submit corrected data under a new digest.

The checked release has 1,030 common historical fixtures through 25 November 2026. A report needs a unique match on competition, season, date, both exact club names and the score. Its contents are the frozen LEM 5.1 shots, MatchNet J-2 and T-60 grids, and the two TacticRL factual reports with the original eligibility disclosures. Reports are historical. The TacticRL v5 anchors retain their own vintage. Missing coverage, name differences and ambiguous identities produce no new report. The API can list a new match without the models having the required event packets or signed calendar.

## Use from a trusted Sport process

Select the production profile and run from a Python environment with modal==1.7.0. All calls use Modal authentication. Keep the results private.

```python
import modal

def sport(name, *args):
    return modal.Function.from_name("vega-sport", name, environment_name="main").remote(*args)

latest = sport("status")
record = sport("report", "m_0vHscK")
```

For a new sealed request, use `key = sport("submit", model, request)` and retrieve `sport("result", key)` after the next cycle. An empty response means there is no receipt yet. Use `sport("infer", model, request)` when the decision deadline requires immediate evaluation. Use `sport("replay", "2026-11-25")` to reconcile a covered date without moving the schedule cursor.

| Model | Input |
| --- | --- |
| lem | mode events and packet from the sealed live_receipts contract. This is the experimental score, separate from the frozen reference. |
| matchnet | mode forecast, input from Prepared.payload, coverage from Prepared.coverage and coverage_sha256 from Prepared.coverage_sha256.hex(). Use the originally verified calendar pin. |
| tacticrl | mode signing, club_id, player_id, as_of_date, optional replace_player_id. Only use Opta identifiers. |

Sport checks the original MatchNet calendar and history hashes before converting the field name for the native model. A prospective request must satisfy the registered January–June 2027 window, lineup, source and issue deadline rules. Private inference does not issue a canonical forecast. There is no automatic conversion from a public fixture summary to missing source observations.

## Deploy or roll back

Set VEGA_FIXTURE_INDEX to the approved private JSON array of Opta fixtures common to the three pinned releases. Rows carry match_id, match_date in ISO day form, match_status, competition, season, home_team, away_team, home_score and away_score. Rebuild the index when the approved coverage changes. Keep the private data outside Git.

```sh
cd backend
MODAL_PROFILE=production-1 modal deploy --env main -m tools.modal_sport
```

Beside its own folder, the worker finds on Modal only the files that `modal_sport.py` sends. A forgotten one passes the deployment. Then the functions that need it fail while the others go on. `WorkerFiles` in `test_ml_modal.py` copies the files sent into an empty folder and starts every program there, with the image's Python when the machine has it. It does not see a file that a function opens later. Put a new file of `dashboard/shared` beside `club-projections.json`, in the folder that `VEGA_SHARED_DIR` names. The same test covers `modal_source.py`.

The worker checks the index hash and the workspace at deployment. It checks every model response against the independently configured pins. When changing releases, verify training and production parity first, update the pins and index together, then verify the next tick and a cached replay. To roll back, restore the previous model versions, worker and corresponding index. Leave historical results in the private volume.

## Current private forecasts

Use `sport("forecasts")` for current private home/draw/away probabilities by Sport fixture ID. Use `sport("prediction", fixture_id)` for one complete result, including the MatchNet grid before kickoff. A missing result means there is no eligible current prediction. Never fall back to a finished-game replay. `sport("event_report", fixture_id)` returns a historical neural LEM receipt. `sport("status")` exposes the rolling, pulse and LEM counters, source timestamps, and unmatched results.

| Scheduled function | UTC schedule | Source and behavior |
| --- | --- | --- |
| vega-sport-source.refresh | Hourly at minute 20 | Check the PannaData Opta manifest used by Sport. Download the six allowed files only on change. Verify sizes, digests and generation before replacing the snapshot. |
| vega-sport.events | Hourly at minute 35 | Match finished Sport fixtures to both teams, competition, date, season and score. Store historical LEM results per event and release digest. |
| vega-sport.roll | Every 15 minutes | Cross-check post-release results against the Sport calendar, then score the next seven days. Recompute on a source, identity or verified result change. A finished match the source does not have yet joins pending_history and repeats no model work. |
| vega-sport.pulse | Every two minutes | During covered fixtures, read Sport live scores and match details and update TacticRL probabilities. |

Coverage includes EPL, Ligue 1, Primeira Liga and UCL. MatchNet uses verified regulation stints after 7 December 2026 and the frozen no-lineup mixture. Clean geometric shot coefficients are refitted on prior half-years of the four competitions. The transfer and injury snapshot retains its release vintage. Check pending_history, gaps and unverified for incomplete coverage. LEM adds the latest five historical xG results per club when available from the same source. These are contextual statistics. Full event streams arrive separately from the live scoreboard.

TacticRL starts from the prospective MatchNet grid. During play the worker applies the public `inplay-v3` clock to the grid's two goal means, with the score and red cards. It reads the current parameters from the dashboard manifest once per pulse and does not call the TacticRL scorer. Unknown cards, another clock version or unreachable parameters withhold the forecast. The scorer's own running formula ignores red cards and stays unused.

From the tenth minute, live xG for both teams also moves the two goal means (`production_clock_chances`). A frozen six-term Poisson regression compares each team's xG so far with what its goal mean implied. Missing, stale or invalid xG leaves the plain clock (`production_clock`). It never counts as zero xG and never withholds a forecast. On 460 past matches of the four competitions the live provider's xG gained 0.0012 log loss over the plain clock (95% interval: a gain of 0.0059 to a loss of 0.0032), so the gain is not established here. It was 0.0021 (0.0008 to 0.0034) on 5,316 matches of all clubs with LEM xG. The halftime calibration still runs in the scorer and uses the observed first-half score, red cards and team xG. This is a private factual projection with no intervention advice. No extra time or penalty shootouts are scored. A missing, stale or suspended update produces no live result. The prematch grid is withheld after kickoff. The worker refuses to issue a late preview, use an archive older than 72 hours, or serve a rolling index older than 45 minutes. Live updates expire after three minutes.

If the scoreboard and detail disagree, the observation is stale, or halftime inputs are incomplete, the pulse can wait eight seconds and read both resources once more. The failed matches share this delay. The worker orders observations by tracking generation and then revision. If another match changes phase, score, cards or generation during the wait, it withholds that forecast. A retry never sends a second inference for a match. `Live retry` and `Live unavailable` identify the match, stage, rejection reason and revision when available. `pulse.recovered` counts usable forecasts obtained on the second read. Check `pulse.errors` separately. A total scoreboard outage still fails the run.

To verify a delayed archive, compare the actual fixture IDs in `rolling.pending_history` and `lem.unresolved` against the finished Sport calendar. The source's `gaps` count only covers fixtures already marked played by the archive. Confirm that LEM event receipts exist, the new rolling grids use the reconciled history, and TacticRL's pre-match probabilities agree with those grids. TacticRL uses the grid and live observations. It has no separate historical ingestion schedule.

Deploy `modal deploy --env main -m tools.modal_source` from backend with each training profile and production-1. Invoke its authenticated refresh function once in each workspace. Compare the four returned digests. The vega-sport-feed volume is local to each workspace. Keep it separate from model releases. Deploy the production Sport worker after the matching Agonetic-Research apps. Invoke events, roll and pulse, inspect status and forecasts, then repeat to confirm unchanged inputs produce no additional model work. No SQL, public distribution, AWS credentials or publication grants are required.

## Private December comparison

The week of 16–22 December 2026 compared the public forecast with MatchNet before kickoff and TacticRL during play. It closed on 23 December at 09:00 UTC, and its page, route and collector left the repository afterwards. The `vega-sport-trial-dec16` volume in `production-1` still holds the observations. The owner stops the `vega-sport-trial` app and deletes the `vega-trial-reader-dec16` secret by hand. Matches since 24 December are compared by `forecast_blend.py` (Private blends, below).

### Through the final whistle

- A fresh regulation clock controls live eligibility. A delayed match can continue beyond three hours while it remains on the rolling calendar. Keep the 180-second freshness and phase checks. A finished, suspended, abandoned or unsupported match cannot produce a new forecast.
- The worker accepts 90+9 or 99 in the second half and the corresponding first-half formats. It uses one normalized clock. Deploy the updated TacticRL scorer to training-3, verify it, then update production-1 before the worker. Roll the worker back first. Model release and half-time weight pins stay unchanged.
- The live MatchNet line projects the frozen grid's two goal means with the score, red cards and Sport clock. It never changes the original pre-match pair. The full grid goes only to TacticRL at halftime. Since the clock change, the running TacticRL and MatchNet lines are the same projection.
- Sport's public clock distribution ends at 90+8. For the private running clock only, retain the final minute of conditional scoring rates scaled by `1 / (1 + added - 7)` from 90+8 onward. At 45 before the break, the two projections keep the full second half and a diminishing share of the last first-half minute. These are display assumptions. No extra-time result or penalty is inferred.
- `sport("gaps", fixture_id)` returns why a started match had no live forecast, oldest change first. Each entry holds the time, stage and reason. `live / scored` marks a recovery. `worker / late_pulse` means the pulse itself did not run for more than five minutes. The log keeps 60 changes per match for 30 days and survives later pulses. Call `sport("gaps")` for every match.
- For a gap, read the worker's `Live clock` records too. A missing pulse cannot be reconstructed from a goal or card's event clock. Never backfill a historical comparison.

## Confirmed line-ups

Within two hours of kickoff `roll` reads the public line-ups. When both elevens are confirmed it asks MatchNet for a second forecast with the T-60 model and stores it as `lineup` on the row. The original row, its grid and its key do not change, and TacticRL still starts from the original grid: the line-up grid was no better during play. `sport("forecasts")` shows `lineup` before kickoff only.

- `vega-sport-source` keeps a `roster` of the season's Opta players per club in the four competitions. `sport_lineup` links a starter by name within the club. A shirt number separates namesakes. One unlinked starter withholds the line-up forecast.
- `rolling.lineups` in `sport("status")` counts the forecasts and gives the reason for every match still waiting: `unpublished`, `unconfirmed`, `incomplete`, `goalkeeper`, `unknown_player`, `foreign`, `no_roster` or an exception name.
- Deploy `vega-sport-source` first, then the MatchNet scorer from Agonetic-Research, then this worker. Roll back in the opposite order. An older scorer rejects the line-up and the original forecast stays.

## Private blends

`forecast_blend` pairs the public forecast with MatchNet before kickoff and records their equal-weight geometric mean. It covers the same four competitions, kickoffs from 24 December 2026 to 30 June 2027. `roll` starts `blend` every 15 minutes. There is no separate cron. The ledger is `blend.json` in vega-sport-private-reports. Nothing public reads it.

- Read the results with `sport("blend_report")`. Each row of `results` names its `reference`, the public forecast it is scored against. Rows with the same reference share the same matches.
- `matchnet` and `blend` are scored against `current`, the public forecast from before the confirmed line-ups. `lineup`, `lineup_blend` (equal weights) and `lineup_fit` (weights fitted before July 2026) are scored against `current_lineup`, the public forecast that knows the elevens. A match without it leaves these three rows and stays in the others. `lineup_blend` pools the two forecasts that know the elevens. `lineup_fit` keeps `current` as the input its weights were fitted on.
- The rows ending in `_over` do the same for over 2.5 goals, as a two-way forecast. `lineup_fit` has none.
- The calendar gives neither the public chance of over 2.5 goals nor the chances with line-ups. In the last hour `blend` reads the chances from `/api/forecasts/match`, then the expected goals and `rho` from `/api/forecasts/live`. It draws the grid of scores with `score_grid` in `forecast.py`, the law of the site.
- Expected goals must give the published chances of their own forecast, to their rounding. Others are refused. Those whose chances are missing are refused too: the kept copy of the chances can be older than the elevens. The next read then gives both.
- The second read gives the expected goals of one forecast, the one that knows the elevens as soon as there is one. The plain forecast's goals are then found behind its chances: under that law only one pair of expected goals between 0.05 and 6 gives them. On the 717 grids that the site published on 25 December, this moves the chance of over 2.5 goals by 0.0001 (median) and by 0.0005 at most.
- A failed read keeps the last good values and never costs the pair. The log gives the match and the cause after `Public forecast unavailable` for the chances, `Public goals unavailable` for the expected goals.
- If the read of the expected goals closes one day, the results and the line-ups go on, `goals` stops growing and the log repeats the refusal for each match.
- From 29 December 2026, 16:06 UTC, the site no longer gives the grid beside its free chances. The matches from then until the deployment of the worker that reads the expected goals have neither goals nor a public line-up forecast. They stay without.
- In the summary, `goals` and `lineups` count the matches that have them. Both must grow with every round of matches: MatchNet's goals cannot be rebuilt after a match.
- With a dead API, 19 matches at the same hour take 36 of the 120 seconds. They take 71 if each first read answers just before its limit and the second never does. Raise the timeout of `blend` before adding competitions.
- `running` compares the chances with the plain clock. The pulse keeps the first forecast of each ten minutes from 10' to 89' in `play.json`. The report averages a match's checkpoints first, then the matches.
- The last pair must fall within the hour before kickoff. No backfill. Rescheduled, postponed, abandoned, awarded, extra-time and shoot-out matches do not count.
- On 5,849 past matches the blend gained 0.0036 log loss (95% interval 0.0012 to 0.0058). Four competitions give about 620 matches by the end of June. Confirming a gain of that size takes about 2,900. Use this run to detect a clear loss or a broken input, not to prove the gain. Promotion is never automatic.
