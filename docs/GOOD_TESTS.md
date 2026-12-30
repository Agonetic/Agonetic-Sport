# Good tests

These 336 tests have caught a real mistake. Read what a test caught before removing it or weakening its assertions.
Three entries are browser checks run by hand. The rest run in CI.

The 28 December 2026 review covered 564 pull requests in the preceding 30 days. We examined all
232 failed jobs on 103 of those requests, including retries and cancelled runs. Five more tests
caught bugs. Three failures in the same test exposed extra live score requests. With the timing
controlled, the check failed on all 30 runs before the fix and passed on all 30 after it.

The review also checked the available local agent sessions for this repository. It found 39 more tests
that failed with earlier code and passed with the correction. Some command output was truncated.
Local entries link to the public change that reproduces the failure. A setup error alone does not count.

The 26 December 2026 review followed 225 failed jobs on pull requests over the preceding 30 days, including retries
and failures in cancelled runs. That review’s entries link to 22 cases from CI, 75 from saved local runs and 17 from
agent reports and review replies on pull requests. Each links to its fix. The same test failed with earlier code
and passed with the correction for 102 of these entries. Nine more caught earlier inputs or deliberately restored
faults. The three manual cases rely on recorded results. A stale expectation or a timing failure alone does not qualify.
The saved reports include earlier versions of the work log. The follow-up review supplemented those reports with direct session history.

Two build checks also caught real regressions. Keep them alongside the named tests below. The worker image
smoke test caught missing imports for [translations](https://github.com/Agonetic/Vega-Sport/actions/runs/46486327258/job/142086886266)
and [name matching](https://github.com/Agonetic/Vega-Sport/actions/runs/51864644863/job/160347500654). The size budget caught ten oversized builds,
including [a duplicated route bundle](https://github.com/Agonetic/Vega-Sport/actions/runs/47515733214/job/145660784254) and
[styles loaded on unrelated pages](https://github.com/Agonetic/Vega-Sport/actions/runs/51763367072/job/160023626278).

[The previous review](https://github.com/Agonetic/Vega-Sport/pull/688) covered 25 November through 25 December, including 120 local
Codex sessions. Its *local* labels come from that review. For 56 of these cases, this review also verified
that the earlier implementation failed and the linked fix passed. Of the original 181 entries, 178 still run,
including three under new names. [The archive fallback was removed](https://github.com/Agonetic/Vega-Sport/pull/715) along with the other three tests.

## `backend/account/test/alarm-lines.test.mjs`

- **Only signed billing incidents ask for review, without customer data, duplicate refunds or access changes** — A signed charge dispute failed to trigger a billing review. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/e5cfafc5754f07645188d59d07451435198e24ac)

## `backend/account/test/stripe.test.mjs`

- **Withdrawal returns the unused change credit to the card, preserves other credit and stays final on a repeat** — Withdrawing after a plan change left unused credit off the card refund. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f)
- **The unused days of monthly Pro and only the unspent part of its upgrade credit are returned** — The refund left out the unused part of an upgrade credit on a monthly plan. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f)
- **After a lost refund, adjustment or cancellation response, a retry converts the credit once** — The retry after a lost payment response returned the wrong amount. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f)
- **No debit on a changed balance during the refund, and the difference is flagged for review** — A balance change during a refund did not raise a billing review. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f)
- **If the credit is spent during the adjustment itself, undo only this adjustment and flag the difference** — Credit spent during an adjustment went unflagged. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f)
- **Without evidence of a matching credit, leave other credits alone and ask for review** — The withdrawal claimed success without proof of a matching credit. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f)
- **Two concurrent withdrawals of a changed subscription refund and offset its credit only once** — Concurrent withdrawals returned too little when the subscription had changed. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f)
- **A refund that returns an unsuccessful status does not consume any change credit or claim success** — A rejected card refund was reported as a successful withdrawal. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f)
- **A pending refund is flagged for review before any credit is removed** — The pending refund used the wrong amount and needed manual review. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f)
- **A repeat after Stripe later rejects a withdrawal refund is left to support** — A repeat request overlooked a refund that the payment service subsequently rejected. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f)
- **A permanent adjustment error after a card refund cannot leave renewal active** — A permanent balance-adjustment error left the withdrawal with the wrong card refund. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f)
- **A lost answer to a concurrent adjustment still unwinds any debit on retry** — A lost balance-adjustment response left the retry with the wrong card refund. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f)

## `backend/api/test/data-versions.test.mjs`

- **VI-27: raw match player stats revalidate after a grade-only change** — A recalculated player grade left the match revision unchanged. The API accepted the old cache validator and served stale grades. [Local report](https://github.com/Agonetic/Vega-Sport/blob/d3ba9ea1630acfc2765c2a236a34932491965c55/WORKLOG.md#L5-L7) · [fix](https://github.com/Agonetic/Vega-Sport/commit/d3ba9ea1630acfc2765c2a236a34932491965c55)

## `backend/api/test/dated-player-inputs.test.mjs`

- **ten leagues read only the five selected matchdays, for profiles and regular pages**: backend/api/src/routes/players.mjs:690 datedAppearances now filters WHERE season_id=${season} (commit e5fc38c8a7) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/51315866844)), *local*
- **the ordinary multi-league page also scopes facts and keeps the first 100 records**: backend/api/src/routes/players.mjs:690 datedAppearances now filters WHERE season_id=${season} (commit e5fc38c8a7) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/51315866844)), *local*
- **ready ten-league comparisons and mixed corrections match live rows, without re-reading clean inputs**: Production SQL at backend/api/src/routes/players.mjs:690 lacked the season filter (WHERE season_id=${season}), fixed in commit e5fc38c8a7 ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/51315866844)), *local*
- **period reads preserve nulls, lineup coverage, position and fresh corrections** — Date-filtered profile totals no longer matched the same calculation using the full set of appearances. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/f39d863ea28dd6a34e2f3396b0d298270a835a59)
- **only date-filtered totals retire the prior validator** — The API returned HTTP 304 for a stale date-filtered total, leaving the old value in the cache. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/f39d863ea28dd6a34e2f3396b0d298270a835a59)

## `backend/api/test/edge-logs.test.mjs`

- **GH149-a: every route has its own family, and the read API serves each family's route**: infra/aws/api.yaml (around line 278, CloudFront EdgeFamily list): rankings.level.history was not registered; commit 32bbe03682 added it ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47589160486))
- **GH204-b: the read API's request line names the route as the edge function does**: infra/aws/api.yaml (around line 278, CloudFront EdgeFamily list): same missing rankings.level.history registration, fixed in 32bbe03682 ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47589160486))

## `backend/api/test/fixtures-season.test.mjs`

- **GH129-b bounds, parameters and the validator**: backend/api/src/routes/cups.mjs YEAR and matches.mjs/reference.mjs SEASON regexes accepted truncated seasons like 2025-26; the new regex rejects them ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47577197395))

## `backend/api/test/forecast-terms.test.mjs`

- **92k: a match with its forecast starts from the published expected goals and their rho** — Live probabilities started from the latest model, so they disagreed with the published forecast. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/calculs/09-audit-2026-11/evidence/forecast-terms/README.md#L66-L70) · [fix](https://github.com/Agonetic/Vega-Sport/commit/709c68d2534310faac08269049f45a94ac112230)
- **92l: a match whose line-ups were read starts from the line-up forecast's own expected goals** — The live read lost the expected goals calculated for confirmed line-ups. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/calculs/09-audit-2026-11/evidence/forecast-terms/README.md#L66-L70) · [fix](https://github.com/Agonetic/Vega-Sport/commit/709c68d2534310faac08269049f45a94ac112230)
- **92m: a match played, its forecast emptied, starts from the kept forecast** — After a match, clearing its current forecast also lost the published starting values. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/calculs/09-audit-2026-11/evidence/forecast-terms/README.md#L66-L70) · [fix](https://github.com/Agonetic/Vega-Sport/commit/709c68d2534310faac08269049f45a94ac112230)
- **92n–92o: without a published forecast, or with expected goals that are no rates, the coefficients as before** — A valid archived forecast was ignored when the current rates were unusable. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/calculs/09-audit-2026-11/evidence/forecast-terms/README.md#L66-L70) · [fix](https://github.com/Agonetic/Vega-Sport/commit/709c68d2534310faac08269049f45a94ac112230)
- **92p: a match's grid is drawn with the rho its forecast was published with** — The score grid used today’s correlation coefficient in place of the published one. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/calculs/09-audit-2026-11/evidence/forecast-terms/README.md#L66-L70) · [fix](https://github.com/Agonetic/Vega-Sport/commit/709c68d2534310faac08269049f45a94ac112230)
- **92k–92p on the base: a match's minute-by-minute read starts from the forecast its fixture shows, its grid from the terms' rho** — With a real database, the match and its minute-by-minute forecast started from different expected goals. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/calculs/09-audit-2026-11/evidence/forecast-terms/README.md#L66-L70) · [fix](https://github.com/Agonetic/Vega-Sport/commit/709c68d2534310faac08269049f45a94ac112230)

## `backend/api/test/gh305-players-and-replacements.test.mjs`

- **GH305-a: parseReadScope accepts l_v\d{7} in leagues= and league= across compact routes and still rejects malformed IDs** — A league with a native ID was rejected as an invalid scope. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/audits/2026-11-29/preuves/gh305-players-replacements/EVIDENCE.md#L63-L70) · [fix](https://github.com/Agonetic/Vega-Sport/commit/69a4ece9b69129f79eb737261766a7bc58b5a91c)
- **GH305-b: clubs competition=, players match=, and player-honours id= accept Agonetic-native v\d{7} IDs** — Valid competition, match and player IDs produced HTTP 400 responses. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/audits/2026-11-29/preuves/gh305-players-replacements/EVIDENCE.md#L63-L70) · [fix](https://github.com/Agonetic/Vega-Sport/commit/69a4ece9b69129f79eb737261766a7bc58b5a91c)

## `backend/api/test/gh374-home-scale.test.mjs`

- **GH374-2: /api/read/home parity across scopes, archive, dirty fallback, UCL raceOpen, empty scope and generation fence** — The weekly best-player selection used stale minutes after a correction across the 60-minute threshold. [Review on #378](https://github.com/Agonetic/Vega-Sport/pull/378#discussion_r4803407288) · [fix](https://github.com/Agonetic/Vega-Sport/commit/c78127557c1eb07f96d76378c5dc7776c5c09a42)
- **GH374-1: /api/read/home?leagues=all EXPLAIN stays indexed with zero temp spills at multi-edition multi-season scale** — The home query missed its match-date index and timed out when many competitions were selected. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/audits/2026-12-04/preuves/gh374-home-dependabot-pr373/EVIDENCE.md#L42-L44) · [fix](https://github.com/Agonetic/Vega-Sport/commit/3c8d5076cfcbdb5c799fdb0f5c9155c0bb1b9a10)

## `backend/api/test/match-absences.test.mjs`

- **79a: an unknown match and a match not started are 404, a parameter 400** — When status was unknown, the API returned absences for a match with a future or unknown kickoff. [Local report](https://github.com/Agonetic/Vega-Sport/blob/c01a77270fd7fd531d22a5819a9718f7af5565b2/WORKLOG.md#L11-L12) · [fix](https://github.com/Agonetic/Vega-Sport/commit/c01a77270fd7fd531d22a5819a9718f7af5565b2)

## `backend/api/test/match-families.test.mjs`

- **finished match actions, ordering, coverage, prior shots and partition bounds** — A completed match returned 404 for the actions used in the public analysis view. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/d8888811c9ae940f2e48d7c8d919d2aa3bd59712)

## `backend/api/test/match-grade-precision.test.mjs`

- **ranking protects hidden and non-finite notes and preserves the measured bounds and request errors** — A non-finite grade made the following player share a rank. [Failed run](https://github.com/Agonetic/Vega-Sport/actions/runs/47568728214) · [fix](https://github.com/Agonetic/Vega-Sport/commit/5fb76d425c33d6018eabf7a8b1d1b7c2b97727cc)
- **ranking and report publish the precise score without changing old fields, even on a same-tenth revision** — A report kept the previous ranking after a correction that changed the exact grade but left the rounded tenth unchanged. [CI](https://github.com/Agonetic/Vega-Sport/actions/runs/52071752510/job/161008095019) · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/06fce8dc8edeac3ae7922ee3d3f2dbaf2833d00e)
- **report accepts an old ranking response and rejects inconsistent or invalid precision** — A report reused an exact grade from a previous ranking even when the new response omitted it. [CI](https://github.com/Agonetic/Vega-Sport/actions/runs/52071752510/job/161008095019) · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/06fce8dc8edeac3ae7922ee3d3f2dbaf2833d00e)

## `backend/api/test/matchdays-lean.test.mjs`

- **GH137M-e parameters**: backend/api/src/routes/cups.mjs YEAR regex accepted truncated season 2025-26 (returned 404 instead of 400); fixed in the production regex ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47577197395))

## `backend/api/test/player-passing-plans.test.mjs`

- **passing uses one team lookup with a bound season and reads only the club’s matches** — The passing query looked up the season again instead of using the season key already available. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/9858477535c9e8e0dd2e4210ab27cc25f214c7db)
- **dated comparison pages keep the same results without repeated page array scans** — A dated comparison page rebuilt an array of player identifiers for each query against the page. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/1428d0d32131b9fb7e4fec1a16985f9db2107b58)

## `backend/api/test/player-profiles.test.mjs`

- **a new edition between scope and body cannot label a selection of the old edition IDs** — An edition added during a profile read let the API return old selections under the new edition without reporting the conflict. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/77e3997932042451bf30d87fe6de6665fe4653af)

## `backend/api/test/players-rollup.test.mjs`

- **single-pass main_role + lazy identity fallback: bidirectional EXCEPT ALL parity and EXPLAIN plan bounds** *local*
- **a seasonal score page keeps complete ties without opening every candidate photo** — Counting ranked players loaded photos for candidates outside the requested page. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/4843befc1f44b02c6a68a07679b3a3dcc7545ae3)

## `backend/api/test/players.test.mjs`

- **rankings and their eligibility** *local*
- **filters: position, search and alias, venue, result, match** *local*

## `backend/api/test/public-cold-reads.test.mjs`

- **substitutes and identity reads stay bounded as other teams, seasons and profiles grow**: Cold reads of /api/teams/.../passing returned 503 DATA_UNAVAILABLE, and the fix rewrites api.team_pass_edges as flat UNION ALL branches in backend/sql/210_audit_secondary_refinements.sql (commit 522421e495) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47592514949)), *local*
- **the player directory reads a separate populated league and keeps both selective results** *local*
- **a corrected player photo reaches both passing and line-ups under their old tags**: The same /api/teams/.../passing 503 timeout under cold reads, fixed in api.team_pass_edges in backend/sql/210_audit_secondary_refinements.sql (commit 522421e495) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47592514949))

## `backend/api/test/rankings.test.mjs`

- **a finished match minute by minute**: backend/api/src/routes/rankings.mjs (around line 565): version was put inside the inplay object, changing the /api/forecasts/live key contract; moved to model.version ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47588209935))
- **the forecast of a match still to play and a league replayed to its end** — Converting the model timestamp to a JavaScript date lost microseconds. The API could no longer find the model for the score grid. [Local report](https://github.com/Agonetic/Vega-Sport/blob/8da731310cb868ee0a5b643730402045078c859b/WORKLOG.md#L20) · [fix](https://github.com/Agonetic/Vega-Sport/commit/8da731310cb868ee0a5b643730402045078c859b)

## `backend/tests/test_account_deploy.py`

- **test_w1_nothing_prepared_deploys_as_today_and_says_so**: infra/aws/deploy.sh worker stack call (around line 1262, panna_sched_stop/panna_sched_target): a default deploy with Panna absent wrote PannaScheduleState; the fix passes it only when set or ENABLED ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/46884677979))
- **test_w2_off_after_on_keeps_what_exists**: infra/aws/deploy.sh worker stack call (around line 1262, panna_sched_stop/panna_sched_target): same defect, a Panna parameter written when Panna is absent; fixed there ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/46884677979))

## `backend/tests/test_alerts.py`

- **test_alert_templates_fit_inline_cloudformation_limit** *local*
- **test_every_alarm_notifies_its_topic_of_alarm_and_verified_recovery** — An event alarm announced a recovery that had never been verified. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/9858477535c9e8e0dd2e4210ab27cc25f214c7db)
- **test_alarms_name_what_the_other_stacks_create** *local*
- **test_GH204_a_the_dashboard** *local*
- **test_TrackA_standalone_daily_and_panna_sync_alarms_bypass_service_group_blind_spot** — A daily job or an import could stop without either of its standalone alarm rules being present. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/eabf75917ca5d77aceeb52d9caaab25c38193594)
- **test_panna_data_and_identity_results_are_independent** — Import and identity results lacked separate signals, so an outage could be hidden by success elsewhere. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/9858477535c9e8e0dd2e4210ab27cc25f214c7db)
- **test_GH459_b_critical_alarms_keep_email_actions_fail_closed** *local*
- **test_GH364_a_normal_t4g_medium_baseline_oscillation_sends_nothing** — Normal database swap use generated warning and recovery emails. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/audits/2026-12-02/preuves/gh364-db-high-swap-repeats/EVIDENCE.md#L65-L67) · [fix](https://github.com/Agonetic/Vega-Sport/commit/ca90a750005fe54a11a1bf13ec68d4e9c40329ce)
- **test_GH364_b_modulo_five_sliding_phase_dip_around_256_mib_sends_nothing** — Small dips between five-minute samples repeatedly triggered the swap alarm. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/audits/2026-12-02/preuves/gh364-db-high-swap-repeats/EVIDENCE.md#L65-L67) · [fix](https://github.com/Agonetic/Vega-Sport/commit/ca90a750005fe54a11a1bf13ec68d4e9c40329ce)
- **test_GH364_c_transient_heavy_batch_burst_sends_nothing** — A short batch of heavy work was treated as sustained swap pressure. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/audits/2026-12-02/preuves/gh364-db-high-swap-repeats/EVIDENCE.md#L65-L67) · [fix](https://github.com/Agonetic/Vega-Sport/commit/ca90a750005fe54a11a1bf13ec68d4e9c40329ce)
- **test_GH364_d_sustained_chronic_swap_alerts_once_despite_brief_dips** — A brief dip during a sustained incident caused eight emails for a single incident. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/audits/2026-12-02/preuves/gh364-db-high-swap-repeats/EVIDENCE.md#L65-L67) · [fix](https://github.com/Agonetic/Vega-Sport/commit/ca90a750005fe54a11a1bf13ec68d4e9c40329ce)
- **test_GH364_g_exact_threshold_boundary_is_strictly_greater** — Swap usage at the exact limit triggered the alarm. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/audits/2026-12-02/preuves/gh364-db-high-swap-repeats/EVIDENCE.md#L65-L67) · [fix](https://github.com/Agonetic/Vega-Sport/commit/ca90a750005fe54a11a1bf13ec68d4e9c40329ce)
- **test_GH450_a_live_stale_feed_ignores_matchday_freshness_waves** — Normal waves of matchday updates triggered six false alerts. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/audits/2026-12-06/preuves/gh450-alerts-anti-flap/EVIDENCE.md#L71) · [fix](https://github.com/Agonetic/Vega-Sport/commit/5447dd56a546ac71088c11d01781991e516f6f45)
- **test_GH450_c_api_p95_does_not_flap_modulo_five_during_sustained_overload** — High API latency triggered repeated alerts during a single sustained slowdown. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/audits/2026-12-06/preuves/gh450-alerts-anti-flap/EVIDENCE.md#L72) · [fix](https://github.com/Agonetic/Vega-Sport/commit/5447dd56a546ac71088c11d01781991e516f6f45)
- **test_GH450_d_api_route_5xx_ignores_stray_errors_and_alerts_once_on_sustained_route_failure** — Two stray route errors in five minutes produced an incident email. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/audits/2026-12-06/preuves/gh450-alerts-anti-flap/EVIDENCE.md#L73) · [fix](https://github.com/Agonetic/Vega-Sport/commit/5447dd56a546ac71088c11d01781991e516f6f45)
- **test_GH450_e_api_5xx_ignores_minor_blip_and_alerts_once_despite_brief_lull** — A lull in one API outage caused a second alert for the same outage. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/audits/2026-12-06/preuves/gh450-alerts-anti-flap/EVIDENCE.md#L74) · [fix](https://github.com/Agonetic/Vega-Sport/commit/5447dd56a546ac71088c11d01781991e516f6f45)
- **test_GH450_f_error_and_throttle_sum_alarms_do_not_echo_or_flap_modulo_five** — The read service sent multiple alert and recovery pairs for a single error spike. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/audits/2026-12-06/preuves/gh450-alerts-anti-flap/EVIDENCE.md#L75) · [fix](https://github.com/Agonetic/Vega-Sport/commit/5447dd56a546ac71088c11d01781991e516f6f45)
- **test_GH450_g_average_alarms_ignore_brief_bursts_and_alert_once_on_sustained_breach** — A short dip hid sustained database CPU pressure. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/audits/2026-12-06/preuves/gh450-alerts-anti-flap/EVIDENCE.md#L76) · [fix](https://github.com/Agonetic/Vega-Sport/commit/5447dd56a546ac71088c11d01781991e516f6f45)
- **test_GH450_h_worker_score_lag_does_not_modulo_five_echo_on_two_minute_spike** — Two minutes of score delays triggered four emails. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/audits/2026-12-06/preuves/gh450-alerts-anti-flap/EVIDENCE.md#L77) · [fix](https://github.com/Agonetic/Vega-Sport/commit/5447dd56a546ac71088c11d01781991e516f6f45)
- **test_GH450_i_systemic_anti_flap_invariant_across_all_alert_templates** — Fourteen alarms still used overlapping five-minute periods that repeated alerts. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/audits/2026-12-06/preuves/gh450-alerts-anti-flap/EVIDENCE.md#L78) · [fix](https://github.com/Agonetic/Vega-Sport/commit/5447dd56a546ac71088c11d01781991e516f6f45)

## `backend/tests/test_archive_corrections.py`

- **test_22s_the_collect_role_plans_and_applies_and_still_cannot_read_agg**: The migration granted SELECT on agg.shot_trajectories to vega_collect, and the fix removes that grant in backend/sql/245_shot_trajectories.sql ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/50063601469))
- **test_22t**: backend/Dockerfile: the COPY of dashboard/shared/legacy-8018e08 (the preserved source baseline) was missing from the image and was added ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/45864051069))

## `backend/tests/test_archive_removal_guards.py`

- **test_24h_every_unprotected_reference_has_the_guard**: backend/sql/188_pannadata_native_tables.sql (DO block near line 569) adds archive_removed_match_id triggers to the 11 new match_id tables the guard test found unprotected ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/46215852663)); Migration backend/sql/195_zero_duplicate_redirects.sql adds the archive_removed_old_match_id guard trigger on core.match_redirects that was missing ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/46552470863)); backend/sql/211_ranking_calibration_and_opta_positions.sql: ops.position_repair_211 had an unguarded reference to core.matches; the fix adds a FOREIGN KEY ... ON DELETE CASCADE, and open_matchday_restore.py ADDED_DEPENDENCIES registers the table ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47637062282)); backend/sql/221_match_preview_insights.sql had no archive guard on agg.team_attacking_zones and agg.team_conceded_by_position; the fix adds the archive_removed_competition_season_id triggers ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47830639609)); agg.shot_trajectories had no archive guard, and the fix adds the archive_removed_match_id trigger in backend/sql/245_shot_trajectories.sql (commit 078e66c8c2) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/50063601469)); ops.identity_baseline_keys, identity_baseline_names and native_identity_additions were unguarded, and the fix adds archive_removed_entity_id triggers in backend/sql/246_native_squad_identity.sql and backend/sql/247_identity_baseline.sql (commit d9f5fa567e) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/50828324406)); Migration backend/sql/260_opta_goal_figures.sql lacked the archive guard; the trigger archive_removed_match_id was added there (commit 007a22bdf2) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/51649430796))

## `backend/tests/test_audit_models.py`

- **test_3_a_fit_that_succeeds_keeps_the_normal_outcome**: backend/vega/worker.py elo_due(): a SQL 42P18 error made the 'elo due' step fail and schedule a retry; the cast fix in elo_due is the production change ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/48195959106))
- **test_1_the_players_coming_back** — A player’s minutes were counted twice when the club played twice on the same day. The planned change to include unused substitutes also changed the expected rows. [Failed run](https://github.com/Agonetic/Vega-Sport/actions/runs/47568728214) · [fix](https://github.com/Agonetic/Vega-Sport/commit/5fb76d425c33d6018eabf7a8b1d1b7c2b97727cc)
- **test_2_the_curve_of_the_matches_back** — A player’s minutes were counted twice when the club played twice on the same day. The planned change to include unused substitutes also changed the expected rows. [Failed run](https://github.com/Agonetic/Vega-Sport/actions/runs/47568728214) · [fix](https://github.com/Agonetic/Vega-Sport/commit/5fb76d425c33d6018eabf7a8b1d1b7c2b97727cc)

## `backend/tests/test_audit_player_aggregates.py`

- **test_1_canceled_matches_do_not_choose_the_cohort**: Traceback shows psycopg 'incomplete placeholder' at preview_insights.py:345 (ATTACKING_ZONES_SQL); the fix doubles the bare '%' in backend/vega/preview_insights.py ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47830639609))
- **test_2_a_cancellation_after_publication_moves_the_player**: Traceback shows psycopg 'incomplete placeholder' at preview_insights.py:345 (ATTACKING_ZONES_SQL); the fix doubles the bare '%' in backend/vega/preview_insights.py ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47830639609))

## `backend/tests/test_award_v22_trophy_weighting.py`

- **test_aw22_db_migration_214_read_inputs_and_v21_upgrade**: backend/vega/award.py reread guard (line 1742, commit 1eb023d93d on another run): the same test with the same assertion passes once the version check is dropped; this run has no fix of its own, so the link rests on the shared test ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47899384009)); backend/vega/award.py reread guard (line 1742), commit 1eb023d93d: the version check was dropped so reread returns 0 for the 2024 season, which the test asserts ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47951597434))

## `backend/tests/test_ci_zones.py`

- **test_i4_the_parts_are_balanced_by_measured_time_and_a_new_unit_weighs_the_median**: Forgotten CI registration: backend/ci/durations.json was refreshed for new test units (commit 56df9b46e4), a borderline call ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/48144049666))
- **test_m_api_sharding_coverage_balance_and_isolation**: Forgotten CI registration: backend/ci/durations.json was refreshed to register the new test file (commit e4049fa24c), a borderline call ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47650178219)); Forgotten CI registration: backend/ci/durations.json lacked timings for new API test files and was refreshed (threshold also lowered in backend/tests/test_ci_zones.py:638, a borderline call) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/51478871206))

## `backend/tests/test_collection_wakeups.py`

- **test_37a_to_37d_four_new_complementary_results_wake_the_elo_once**: daily() asserts no error=; the error is the elo_due 42P18 failure fixed in backend/vega/worker.py elo_due (inferred from the same daily path, not shown in the truncated output) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/48195959106))
- **test_37e_37f_a_corrected_withdrawn_or_restored_complementary_match_wakes_the_elo_once**: daily() asserts no error=; the error is the elo_due 42P18 failure fixed in backend/vega/worker.py elo_due (inferred from the same daily path) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/48195959106))
- **test_51k_the_internationals_wake_the_elo_as_the_nations_league_does**: daily() asserts no error=; the error is the elo_due 42P18 failure fixed in backend/vega/worker.py elo_due (inferred from the same daily path) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/48195959106))
- **test_51k_without_an_elo_run_internationals_alone_are_due**: daily() asserts no error=; the error is the elo_due 42P18 failure fixed in backend/vega/worker.py elo_due (inferred from the same daily path) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/48195959106))
- **test_51k_an_older_season_s_internationals_wake_the_elo**: daily() asserts no error=; the error is the elo_due 42P18 failure fixed in backend/vega/worker.py elo_due (inferred from the same daily path) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/48195959106))
- **test_51k_a_run_of_another_national_method_is_due_once**: daily() asserts no error=; the error is the elo_due 42P18 failure fixed in backend/vega/worker.py elo_due (inferred from the same daily path) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/48195959106))
- **test_50n_an_internationals_edition_renames_no_team**: daily() asserts no error=; the error is the elo_due 42P18 failure fixed in backend/vega/worker.py elo_due (inferred from the same daily path) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/48195959106))
- **test_55d_a_league_a_nation_named_in_english_by_the_internationals_stays_national_and_ranked**: daily() asserts no error=; the error is the elo_due 42P18 failure fixed in backend/vega/worker.py elo_due (inferred from the same daily path) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/48195959106))
- **test_55e_55f_the_elo_is_due_when_its_national_teams_change**: daily() asserts no error=; the error is the elo_due 42P18 failure fixed in backend/vega/worker.py elo_due (inferred from the same daily path) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/48195959106))
- **test_56i_the_pass_that_redoes_the_elo_ranks_again_the_years_that_read_the_earlier_one**: daily() asserts no error=; the error is the elo_due 42P18 failure fixed in backend/vega/worker.py elo_due (inferred from the same daily path) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/48195959106))
- **test_60p_a_year_whose_race_is_missing_or_of_another_version_or_settings_is_ranked_again_once**: daily() asserts no error=; the error is the elo_due 42P18 failure fixed in backend/vega/worker.py elo_due (inferred from the same daily path) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/48195959106))

## `backend/tests/test_dated_players.py`

- **test_late_commit_survives_refresh_and_idle_calculator_drain** — A change committed during a refresh left a match missing from dated player totals after the calculator went idle. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/68de0bc0bc49c073a1c41529ef0701792ba8d25e)
- **test_temporarily_unrecognized_storage_never_republishes_old_rows** *local*
- **test_move_to_another_season_with_a_cached_pre_match_lineup** *local*
- **test_worker_handles_missing_migration_and_retries_failed_page_without_starvation** — A failed refresh blocked a later match from reaching dated player totals. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/68de0bc0bc49c073a1c41529ef0701792ba8d25e)
- **test_bounded_date_backfill_and_replay** *local*

## `backend/tests/test_deploy_flow.py`

- **test_GH157_w_a_migrate_task_still_running_is_waited_for_by_the_next_deploy**: infra/aws/deploy.sh migrate_task (around line 953): the client token was time-only and collided within one second; commit 6670b9f3f6 added the MIGRATE_SEQ counter ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/46220976074))
- **test_VI135_k_auto_component_selection_and_safe_fallback** — An automatic worker-only deploy tried to read an API-only payment setting. [Failed run](https://github.com/Agonetic/Vega-Sport/actions/runs/51478871206) · [fix](https://github.com/Agonetic/Vega-Sport/commit/32be090cd577e4f00266ed729633f5d06c17c351)
- **test_VI135_i_api_only_deploy_and_guards** — An API-only deployment could proceed with no record of the deployed SQL version. [Local report](https://github.com/Agonetic/Vega-Sport/blob/c01a77270fd7fd531d22a5819a9718f7af5565b2/WORKLOG.md#L11-L12) · [fix](https://github.com/Agonetic/Vega-Sport/commit/c01a77270fd7fd531d22a5819a9718f7af5565b2)

## `backend/tests/test_deploy_grants.py`

- **test_GH157_ab_each_documented_command_gives_what_its_template_needs** — The documented manual command would have dropped the existing PassKeys parameter. [Failed run](https://github.com/Agonetic/Vega-Sport/actions/runs/51478871206) · [fix](https://github.com/Agonetic/Vega-Sport/commit/32be090cd577e4f00266ed729633f5d06c17c351)

## `backend/tests/test_deploy_migrations.py`

- **test_48j_production_s_schema_then_the_reviewed_migrations_once**: Forgotten registration: backend/vega/open_matchday_restore.py REVIEWED_SCHEMAS (line ~191) gained 203_p0_provider_contract.sql, a production file (commit 7355ce8e1d) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47561253908))

## `backend/tests/test_dfb_periods.py`

- **test_every_key_from_clean_and_rds_preimage_through_repeat_and_read_api**: ETags differed between processes (randomUUID in REPRESENTATION); fixed in backend/api/src/data-versions.mjs:391 with codeDigest (commit 6ff04f4f1a) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/45848724408))

## `backend/tests/test_final_whistle.py`

- **test_wr34_a_whole_pass_waits_its_turn_and_a_match_that_ends_goes_before_the_night_s_round** — A competition could wait indefinitely while other tables took its place in the queue. [Reported in #748](https://github.com/Agonetic/Vega-Sport/pull/748) · [fix](https://github.com/Agonetic/Vega-Sport/commit/8f5b1c5d53bf909ff26231265c4390e41bbe5c7d)
- **test_wr34_an_edition_whose_pass_fails_does_not_hold_back_the_others** — One failed calculation stopped the competitions behind it. [Reported in #748](https://github.com/Agonetic/Vega-Sport/pull/748) · [fix](https://github.com/Agonetic/Vega-Sport/commit/8f5b1c5d53bf909ff26231265c4390e41bbe5c7d)
- **test_wr34_an_edition_that_fails_leaves_the_lists_of_the_others_and_the_cohorts_to_be_done** — One failed competition blocked player lists and comparisons for the others. [Reported in #748](https://github.com/Agonetic/Vega-Sport/pull/748) · [fix](https://github.com/Agonetic/Vega-Sport/commit/e7e0fdbc26cd9099c1fc7b38ae97c220f36693b3)
- **test_wr33_a_daily_pass_that_fails_has_asked_for_the_editions_played** — A failed night left the day’s competitions out of the recalculation queue. [Reported in #748](https://github.com/Agonetic/Vega-Sport/pull/748) · [fix](https://github.com/Agonetic/Vega-Sport/commit/8f5b1c5d53bf909ff26231265c4390e41bbe5c7d)

## `backend/tests/test_fixture_results.py`

- **test_schedule_only_updates_a_prior_result_and_moved_key_replaces_old_sides** *local*
- **test_one_shot_does_not_invent_response_season_or_trust_bad_native_label** *local*

## `backend/tests/test_forecast.py`

- **test_p248_numpy_is_pinned_once_beside_the_worker_s_pins** — The worker still selected urllib3 2.7.0. The dependency check now keeps the version floor that caught it. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/audits/2026-12-04/preuves/gh374-home-dependabot-pr373/EVIDENCE.md#L45-L46) · [fix](https://github.com/Agonetic/Vega-Sport/commit/3c8d5076cfcbdb5c799fdb0f5c9155c0bb1b9a10)

## `backend/tests/test_gh305_replacement_perf.py`

- **test_gh305_e_and_f_explain_plans_use_new_index_and_bounded_buffers**: The CI change synchronous_commit=off in .github/workflows/ci.yml broke the VACUUM visibility map and buffer counts; the flag was reverted there (commit 9dc08df522) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/46644313745))

## `backend/tests/test_gh440_standings_phases.py`

- **test_fm_ph_9_argentina_repeated_groups_need_independent_results** — The importer rejected legitimate repeated Argentine groups, even with separate results for each stage. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/352d8804500a3e512c5e0db580f198b9a0d2df58)

## `backend/tests/test_live.py`

- **test_feed_then_hand_over_to_core**: backend/vega/live/ingestor.py ~L3425: the handoff payload carried state on score corrections it should not; the condition was narrowed to the real cases ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47577197395))

## `backend/tests/test_live_pitchapi_e2e.py`

- **test_PL24_PL25_PL26_discrepancy_durability_shootout_reschedule_weather_delay_and_forced_finish**: backend/vega/live/ingestor.py: a settled match with an open handoff mismatch was re-checked only every 1800 s, so goal:1:scorer stayed open; the fix adds SETTLED_MISMATCH_CHECK_INTERVAL = 300.0 and uses it ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/48106918237))
- **test_TrackA_PL33_PL35_pg_handoff_funnel_mismatch_history_and_core_settled_broadcast**: backend/vega/live/ingestor.py: a settled match with an open handoff mismatch was re-checked only every 1800 s, so goal:1:scorer stayed open; the fix adds SETTLED_MISMATCH_CHECK_INTERVAL = 300.0 and uses it ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/48106918237))
- **test_pl53_pl54_pr362_codex_missing_core_audit_and_funnel_retry**: backend/vega/live/ingestor.py: a settled match with an open handoff mismatch was re-checked only every 1800 s, so goal:1:scorer stayed open; the fix adds SETTLED_MISMATCH_CHECK_INTERVAL = 300.0 and uses it ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/48106918237))

## `backend/tests/test_live_pitchapi_stream_e2e.py`

- **test_generic_rate_limit_applies_to_both_live_routes**: backend/vega/live/ingestor.py: the cost PR's DETAIL_VIEWS_REFRESH_INTERVAL 15.0 -> 60.0 changed the request count the route test expects; the fix reverts the production constant to 15.0 ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/48086537249))
- **test_pl52_pr370_codex_flush_pending_embargo_enforces_shared_deadline** — A worker that had run out of time still attempted ten writes. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/audits/2026-12-04/preuves/gh374-home-dependabot-pr373/EVIDENCE.md#L49-L50) · [fix](https://github.com/Agonetic/Vega-Sport/commit/3c8d5076cfcbdb5c799fdb0f5c9155c0bb1b9a10)

## `backend/tests/test_live_v2_rate_limit_and_enrichment.py`

- **test_astra_r1_regressions_P1_1_P1_2_P1_3_P2_3_P2_6_P2_7_P2_16** — A rolling update could leave old live workers unable to read the new detail-view keys. The handoff also needed to preserve the official score. [Local report](https://github.com/Agonetic/Vega-Sport/blob/14ab06a01e86ea65dd841cf077cd337e1a891ae1/WORKLOG.md#L10-L13) · [fix](https://github.com/Agonetic/Vega-Sport/commit/14ab06a01e86ea65dd841cf077cd337e1a891ae1)
- **test_astra_r2_regressions_P1_1_P2_1_P2_4_P2_8_P2_9** — A tiny fractional remainder in the request quota overflowed the calculation of the next poll time. [Local report](https://github.com/Agonetic/Vega-Sport/blob/14ab06a01e86ea65dd841cf077cd337e1a891ae1/WORKLOG.md#L10-L13) · [fix](https://github.com/Agonetic/Vega-Sport/commit/14ab06a01e86ea65dd841cf077cd337e1a891ae1)

## `backend/tests/test_lot0_schema_and_league_v41.py`

- **test_l0_8_a_new_season_s_first_matches_do_not_stand_for_the_league** — One opening match made the two sides stand in for all 20 clubs when calculating league strength. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/calculs/09-audit-2026-11/evidence/league-level-season-start/README.md#L21-L25) · [fix](https://github.com/Agonetic/Vega-Sport/commit/3a5a3d11ad3853a6bcfd76ec73044f8c36305ec2)
- **test_l0_8d_a_latest_season_barely_begun_is_written_at_the_league_s_standing_level** — The opening round replaced the established league rating with a two-club estimate. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/calculs/09-audit-2026-11/evidence/league-level-season-start/README.md#L21-L25) · [fix](https://github.com/Agonetic/Vega-Sport/commit/3a5a3d11ad3853a6bcfd76ec73044f8c36305ec2)
- **test_l0_8f_a_league_cut_down_opens_on_its_matches_played** — After a league shrank, the rating did not switch from 18 clubs to 12 at the fourth round. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/calculs/09-audit-2026-11/evidence/league-level-season-start/README.md#L21-L25) · [fix](https://github.com/Agonetic/Vega-Sport/commit/3a5a3d11ad3853a6bcfd76ec73044f8c36305ec2)
- **test_l0_8_e2e_a_season_barely_begun_is_read_on_the_league_s_clubs** — After the ratings refresh, the public view counted just the first two clubs to play. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/calculs/09-audit-2026-11/evidence/league-level-season-start/README.md#L21-L25) · [fix](https://github.com/Agonetic/Vega-Sport/commit/3a5a3d11ad3853a6bcfd76ec73044f8c36305ec2)

## `backend/tests/test_match_highlights.py`

- **test_youtube_is_never_asked_more_than_by_whole_passes_alone** — The extra video checks spent more requests than the regular passes saved. [Reported in #770](https://github.com/Agonetic/Vega-Sport/pull/770) · [fix](https://github.com/Agonetic/Vega-Sport/commit/88045c7b2a98958d4cbacd6aa85d4d0e8bb444bf)
- **test_what_was_spared_is_not_kept_for_the_next_day_nor_by_a_new_process** — The video checks had no daily or per-process limit on reusing saved requests. [Reported in #770](https://github.com/Agonetic/Vega-Sport/pull/770) · [fix](https://github.com/Agonetic/Vega-Sport/commit/88045c7b2a98958d4cbacd6aa85d4d0e8bb444bf)
- **test_refresh_keeps_covered_fixtures_in_ambiguity_guard_and_honors_time_budget** — A highlights video could be assigned to the wrong game when the same clubs played twice in a week. [Review on #471](https://github.com/Agonetic/Vega-Sport/pull/471#discussion_r4824270013) · [fix](https://github.com/Agonetic/Vega-Sport/commit/288d7355c19f42cf7cfb51a009a39882b30a3f1a)

## `backend/tests/test_ml_prospective_ledger.py`

- **test_signed_t60_recovery_after_loss_of_snapshot_and_identity_binding** — Recovery of a signed pre-match forecast failed because the ledger rejected its restored lineup identity. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/796cb1b9cde5d3f289c5e74f977095a3e832b21d)

## `backend/tests/test_mls_sprint_season.py`

- **test_a1_each_match_goes_to_its_season_whatever_the_label** — Collection stopped on jobs without an attempt count. The worker now treats them as first attempts. [Failed run](https://github.com/Agonetic/Vega-Sport/actions/runs/51921346357) · [fix](https://github.com/Agonetic/Vega-Sport/commit/b1eb6bb6c78cbb3f67e0b9da8de541dd4fdb2cd3)
- **test_a2_a_match_without_a_date_follows_its_label** — Collection stopped on jobs without an attempt count. The worker now treats them as first attempts. [Failed run](https://github.com/Agonetic/Vega-Sport/actions/runs/51921346357) · [fix](https://github.com/Agonetic/Vega-Sport/commit/b1eb6bb6c78cbb3f67e0b9da8de541dd4fdb2cd3)
- **test_a4_the_catalogue_opens_each_season_under_its_competition** — Collection stopped on jobs without an attempt count. The worker now treats them as first attempts. [Failed run](https://github.com/Agonetic/Vega-Sport/actions/runs/51921346357) · [fix](https://github.com/Agonetic/Vega-Sport/commit/b1eb6bb6c78cbb3f67e0b9da8de541dd4fdb2cd3)
- **test_a5_the_calendar_and_the_profile_are_asked_under_mls_s_key** — Collection stopped on jobs without an attempt count. The worker now treats them as first attempts. [Failed run](https://github.com/Agonetic/Vega-Sport/actions/runs/51921346357) · [fix](https://github.com/Agonetic/Vega-Sport/commit/b1eb6bb6c78cbb3f67e0b9da8de541dd4fdb2cd3)
- **test_a6_read_twice_and_by_both_ways_nothing_moves** — Collection stopped on jobs without an attempt count. The worker now treats them as first attempts. [Failed run](https://github.com/Agonetic/Vega-Sport/actions/runs/51921346357) · [fix](https://github.com/Agonetic/Vega-Sport/commit/b1eb6bb6c78cbb3f67e0b9da8de541dd4fdb2cd3)
- **test_c1_the_second_source_never_opens_the_next_season_early** — Collection stopped on jobs without an attempt count. The worker now treats them as first attempts. [Failed run](https://github.com/Agonetic/Vega-Sport/actions/runs/51921346357) · [fix](https://github.com/Agonetic/Vega-Sport/commit/b1eb6bb6c78cbb3f67e0b9da8de541dd4fdb2cd3)

## `backend/tests/test_modal_pulse.py`

- **test_halftime_update_arrives_between_reads** — The half-time update arrived between two reads and the game disappeared from the report. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/427f9b3c6749cdf6f8b0004272806103a3c19503)
- **test_recheck_rejects_suspension_revision_rollback_and_persistent_gaps** — A single read missed the follow-up check for a suspension, an older revision or a persistent data gap. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/427f9b3c6749cdf6f8b0004272806103a3c19503)
- **test_model_failure_never_replays_or_logs_payload** — The live report misclassified a model error and lost the information needed to diagnose it. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/427f9b3c6749cdf6f8b0004272806103a3c19503)
- **test_failed_shared_reread_keeps_healthy_sibling** — The worker skipped the second read needed to recover an incomplete feed while keeping a healthy game. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/427f9b3c6749cdf6f8b0004272806103a3c19503)
- **test_freshness_still_applies_after_inference** — A game whose data expired during scoring still appeared in the live report. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/427f9b3c6749cdf6f8b0004272806103a3c19503)
- **test_initial_board_timeout_recovers_once** — One timeout on the first scoreboard request stopped the entire report. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/427f9b3c6749cdf6f8b0004272806103a3c19503)
- **test_board_can_fail_twice_but_cannot_overwrite_the_previous_report** — The worker gave up after the first failed scoreboard read instead of using its one recovery attempt. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/427f9b3c6749cdf6f8b0004272806103a3c19503)
- **test_revision_counter_can_restart_only_in_a_new_generation** — The worker missed a valid revision reset when a new generation of the feed started. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/427f9b3c6749cdf6f8b0004272806103a3c19503)
- **test_sibling_moving_out_of_halftime_while_waiting_is_withheld** — The report retained a game that had already left half-time while the worker waited for another game. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/427f9b3c6749cdf6f8b0004272806103a3c19503)
- **test_malformed_model_time_or_probability_never_reaches_the_reader** — Malformed minutes or probabilities reached the published results. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/427f9b3c6749cdf6f8b0004272806103a3c19503)
- **test_invalid_or_finished_stoppage_cannot_reach_model** — The model scored four invalid stoppage-time records. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/7f40289ad979147bf5af0f09dc808dcfa5c4eb37)

## `backend/tests/test_models.py`

- **test_power_rankings_of_players**: backend/vega/power.py is_measured_league is_anchor branch (around lines 817-822, call at around line 1388): the league_levels.linked flag the test checks is the measured gate that the fix corrected ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47951597434))
- **test_player_levels_beside_the_ranking**: backend/vega/level.py levels(): previous-season minutes at a position without stored components were silently dropped; the legacy fallback fix in that file is the production change ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47586372018))
- **test_player_levels_of_two_years_are_computed_oldest_first**: backend/vega/level.py levels(): the legacy pre-v10 two-season fallback restores previous-season minutes that were dropped; the test's exact expected defence value depends on it ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47586372018))
- **test_60_the_race_is_computed_and_stored_by_the_ranking_s_run**: backend/vega/power.py is_measured_league is_anchor branch (around line 817): the None ranks came from the measured-league gate; the fix in 1eb023d93d corrected it ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47951597434))
- **test_60h_a_league_with_one_match_to_play**: backend/vega/power.py is_measured_league (around line 817, is_anchor): the None ranks came from the measured-league gate, which commit 1eb023d93d corrected (award.py reread guard, line 1742, is in the same commit) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47951597434))
- **test_60k_a_keeper_not_measured_is_out_of_the_race**: backend/vega/power.py is_measured_league is_anchor branch (around line 817): the reason changed from league to keeper_data once the anchor league counts as measured; fixed in 1eb023d93d ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47951597434))
- **test_60z_a_failure_of_the_race_never_blocks_the_ranking_or_the_level**: backend/vega/level.py: rows were unordered and component floats were not rounded, so the snapshot differed between runs; commit 2e06a61f76 sorts the rows deterministically and rounds the floats ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47638476141))
- **test_60ac_players_at_the_edges_of_the_individual_part**: backend/vega/power.py is_measured_league is_anchor branch (around line 817): the None ranks came from the measured-league gate; the fix in 1eb023d93d corrected it ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47951597434))
- **test_60ae_one_honour_per_team_and_real_competition**: backend/vega/award.py read_inputs called the non-existent unified_engine.award_stake, and the fix calls award_match_stake at about line 1530 (commit 85a719d71d) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/48020823275))
- **test_60ag_a_final_takes_its_shoot_out_from_its_copy**: The same award.py read_inputs AttributeError on unified_engine.award_stake, fixed by the award_match_stake call in backend/vega/award.py (commit 85a719d71d) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/48020823275))
- **test_60at_a_listed_final_without_a_shoot_out_or_a_copy**: The same award.py read_inputs AttributeError on unified_engine.award_stake, fixed by the award_match_stake call in backend/vega/award.py (commit 85a719d71d) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/48020823275))

## `backend/tests/test_open_matchday_window.py`

- **test_41o_the_elo_runs_once_after_a_creation_and_covers_the_created_matches**: daily() asserts no error=; the error is the elo_due 42P18 failure fixed in backend/vega/worker.py elo_due (inferred from the same daily path) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/48195959106))

## `backend/tests/test_panna_fargate_infra.py`

- **test_PN27_PN28_fargate_task_uses_ephemeral_storage_and_vega_collect** — The worker template lacked the task definition needed to run the scheduled PannaData import. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/113a3e3d68bf6953d415c787d4f33e3944655ea1)
- **test_silent_early_eof_restarts_transfer** — A short download raised an integrity error without restarting the transfer. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/9858477535c9e8e0dd2e4210ab27cc25f214c7db)
- **test_interrupted_asset_then_504_then_verified_success** — An interrupted download aborted the import before a later retry could succeed. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/9858477535c9e8e0dd2e4210ab27cc25f214c7db)
- **test_retry_limit_and_permanent_failures** — A temporary download failure exhausted the retry loop after just one attempt. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/9858477535c9e8e0dd2e4210ab27cc25f214c7db)
- **test_catalog_retry_is_per_tag** — A temporary catalogue error escaped without the retry for the affected tag. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/9858477535c9e8e0dd2e4210ab27cc25f214c7db)

## `backend/tests/test_panna_hotfix_pn84_pn85_e2e.py`

- **test_pn84_map_situation_all_opta_strings_and_xg_scoring** — The importer treated an open-play shot as a penalty and assigned the penalty probability. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/audits/2026-12-03/preuves/hotfix-pn84-pn85/EVIDENCE.md#L50-L51) · [fix](https://github.com/Agonetic/Vega-Sport/commit/e7a21aa43e884968bf8f8c2a6ff46bcd379b5be3)
- **test_pn85_panna_bio_vs_transfermarkt_no_deadlock_and_ascending_lock_order** — Two simultaneous imports locked players in different orders and deadlocked. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/audits/2026-12-03/preuves/hotfix-pn84-pn85/EVIDENCE.md#L53-L54) · [fix](https://github.com/Agonetic/Vega-Sport/commit/e7a21aa43e884968bf8f8c2a6ff46bcd379b5be3)

## `backend/tests/test_panna_identity_guard_e2e.py`

- **test_native_addition_stays_usable_until_retired** — The preservation audit omitted the inventory of player keys added after the original snapshot. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/7eb9eacdd836a05c3515fcbb6af115bdd8a87b9f)
- **test_registry_checks_stream_under_collector_memory_limit** *local*
- **test_timezone_and_refreshed_review_text_are_not_decisions** — The identity check treated a time zone or a refreshed description as a different review decision. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/d9f5fa567e7d10092325bb706411a9df9a62c5d9)

## `backend/tests/test_panna_native_identity_e2e.py`

- **test_asset_integrity_history_unbound_and_replay** *local*
- **test_plans_bound_lineups_to_one_partition_and_no_temp_writes** *local*
- **test_native_bio_and_name_cannot_claim_player_without_independent_corroboration** *local*
- **test_readonly_fixture_replay_before_first_snapshot** *local*
- **test_native_contradiction_deferred_until_all_comparisons_succeed** — A disputed link entered the review queue before the remaining player comparisons had finished. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/1c7f7231223ec8836c0404dc3c6376831cbda2b5)

## `backend/tests/test_panna_native_sync_e2e.py`

- **test_retired_batch_is_unusable_even_in_legacy_writers** — An older import path still used a player link from a retired batch. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/5e0ddedfeb71c3a298e377ac3f627ae8336a9d65)
- **test_preservation_evidence_uses_batch_and_counts_only** *local*
- **test_pending_native_recovery_only_reconciles_identity_once** *local*
- **test_late_evidence_unchanged_native_v1** — A damaged file awaiting a second identity check was accepted on a legacy checkpoint. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/1dd75c021d859442f1f27b772f8d7d1fac0baf17)
- **test_late_evidence_unchanged_lineup** — An unchanged lineup file could be corrupt and still be reported as successfully collected. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/1dd75c021d859442f1f27b772f8d7d1fac0baf17)
- **test_late_evidence_changed_file_outside_write_window** — A changed file outside the normal update period skipped recovery of unresolved player links. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/1dd75c021d859442f1f27b772f8d7d1fac0baf17)
- **test_late_evidence_unbound_match_without_candidate** — A damaged pending file went undetected when its match had no candidate link. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/1dd75c021d859442f1f27b772f8d7d1fac0baf17)
- **test_corrected_roster_unlocks_unchanged_lineup_once** — Correcting a squad list failed to trigger a fresh identity check on the unchanged lineup. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/1343b28bfdd755f3c637a0c339706783828389b5)
- **test_independent_spelling_unlocks_unchanged_lineup_once** — The import linked a player before an independent spelling established the match. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/1343b28bfdd755f3c637a0c339706783828389b5)
- **test_completed_transfer_veto_retries_after_date_correction** — An import linked a player even though a completed transfer placed them elsewhere on the match date. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/bf1ecc9fe3866c1b5e69e7d145512d513f0343e4)
- **test_minutes_disagreement_retries_after_independent_correction** — An import linked a player despite conflicting evidence about minutes played. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/bf1ecc9fe3866c1b5e69e7d145512d513f0343e4)
- **test_late_evidence_second_opponent_unchanged_fixtures** — A fixture file was ignored after new evidence identified the other team. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/1dd75c021d859442f1f27b772f8d7d1fac0baf17)
- **test_wait_for_current_match_key_on_unchanged_fixtures** — A fixture was linked before its match had a current provider key. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/7eb9eacdd836a05c3515fcbb6af115bdd8a87b9f)
- **test_wait_for_independent_name_on_unchanged_fixtures** — A display name alone was enough to establish a team link. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/7eb9eacdd836a05c3515fcbb6af115bdd8a87b9f)
- **test_wait_for_fixture_hold_release_on_unchanged_fixtures** — A released review hold did not cause an unchanged fixture file to be checked again. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/7eb9eacdd836a05c3515fcbb6af115bdd8a87b9f)
- **test_bad_pending_file_does_not_promote_or_lose_the_checkpoint** *local*

## `backend/tests/test_panna_native_validation_e2e.py`

- **test_operator_never_holds_the_snapshot_during_files_or_predictions** — A database transaction stayed open while the validator read files and made predictions. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/1c7f7231223ec8836c0404dc3c6376831cbda2b5)
- **test_disputed_participation_is_not_counted_as_an_independent_success** — An appearance disputed by the data sources was counted as independent confirmation. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/bf1ecc9fe3866c1b5e69e7d145512d513f0343e4)

## `backend/tests/test_panna_phase3_outfield_gk_and_uefa_qualifying.py`

- **test_audit_regressions_sub_position_codes_opta_quiet_sub_gk_self_heal_and_dirty_agg** — The preview calculation passed a bare % to psycopg. A refresh raised an error before publishing the new data. [Failed run](https://github.com/Agonetic/Vega-Sport/actions/runs/47830639609) · [fix](https://github.com/Agonetic/Vega-Sport/commit/d7b56881c6ee4abebc74c3c9411b4a09dd0f6b28)
- **test_fm2a_2c_uefa_qualifying_isolation_and_sportscore_requalification** — The preview calculation passed a bare % to psycopg. A refresh raised an error before publishing the new data. [Failed run](https://github.com/Agonetic/Vega-Sport/actions/runs/47830639609) · [fix](https://github.com/Agonetic/Vega-Sport/commit/d7b56881c6ee4abebc74c3c9411b4a09dd0f6b28)

## `backend/tests/test_panna_public_history_e2e.py`

- **test_scoped_sample_plan_at_registry_scale** — A small history sample scanned over 80,000 rows against a limit of 4,096. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/1dd75c021d859442f1f27b772f8d7d1fac0baf17)
- **test_failed_sample_reports_only_stage_and_sqlstate** — A failed history sample omitted the database error code needed to identify the cancellation. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/1dd75c021d859442f1f27b772f8d7d1fac0baf17)

## `backend/tests/test_panna_recovery_e2e.py`

- **test_conflicting_duplicates_abstain_in_both_orders** — Conflicting player records produced a link instead of leaving the identity undecided. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/1dd75c021d859442f1f27b772f8d7d1fac0baf17)
- **test_partial_file_preserves_independent_lineup_for_late_claim** — A partial file changed a lineup that should have been preserved until the player could be identified. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/1dd75c021d859442f1f27b772f8d7d1fac0baf17)
- **test_native_prerequisite_failure_keeps_downstream_assets_retryable** — A failed prerequisite advanced a later file’s checkpoint and could prevent a retry. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/e1ccf9288ff05764dd8454e648eccf03b2981122)
- **test_native_fixture_alias_held_without_rolling_back_other_editions** — A conflicting fixture identifier failed the import for unrelated editions. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/e1ccf9288ff05764dd8454e648eccf03b2981122)
- **test_historical_result_wakes_waiting_clubs_only_once** *local*
- **test_native_schedule_requires_trusted_opponent_and_no_competing_key** — A team could be linked without a trusted opponent or in spite of a competing key. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/e1ccf9288ff05764dd8454e648eccf03b2981122)
- **test_isolated_outage_and_asset_failure** *local*
- **test_unavailable_cached_player_file_blocks_lineup_completion** *local*
- **test_no_false_completion_from_incomplete_or_manual_runs** *local*
- **test_incomplete_external_catalog_deferred_by_release_and_resumed** *local*
- **test_scheduled_recovery_from_legacy_outage** *local*
- **test_zero_opta_rejected_before_attribution** — A snapshot with no Opta links was reported as healthy. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/9858477535c9e8e0dd2e4210ab27cc25f214c7db)
- **test_recovery_requires_all_three_scopes_and_reverse_stage** *local*
- **test_operator_bridge_requires_player_and_team_links_only** — The bridge accepted a snapshot without the required player or team links. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/9858477535c9e8e0dd2e4210ab27cc25f214c7db)
- **test_deferred_reconciliation_sees_settled_history_without_rewriting_facts** *local*
- **test_native_changed_pending_files_recover_identities_without_replacing_history** — Recovery lost a provisional player who appeared only in the match statistics. [Failed run](https://github.com/Agonetic/Vega-Sport/actions/runs/51038823574) · [fix](https://github.com/Agonetic/Vega-Sport/commit/eabc060c1eda6b27b21279e5bf29115bdc30ace0)
- **test_archived_reep_manifest_or_file_stops_immediately** — The downloader retried archived records after it already knew the manifest or file was unavailable. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/fd77de3b53ccdd75a47944fafbf3ebfd9ac5d9f7)
- **test_deferred_replay_exactly_once** — Recovery skipped a deferred file that should have been processed once. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/fd77de3b53ccdd75a47944fafbf3ebfd9ac5d9f7)

## `backend/tests/test_panna_schema.py`

- **test_GH278_S1_d_the_pitch_writer_leaves_a_governed_pair_alone** — A later provider update overwrote a verified 1–1 half-time score with 0–3. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/0670ef6a3e242db841901764fc6224e4a6dc6e29)

## `backend/tests/test_perf_bdd_worker.py`

- **test_PERF_WRK_4_calculator_defers_edition_rollups_when_tracker_passed**: Traceback shows the refresh raising at preview_insights.py:345 (ATTACKING_ZONES_SQL); the fix doubles the bare '%' in backend/vega/preview_insights.py ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47830639609))
- **test_PERF_WRK_2_elo_due_watermark_skips_redundant_anti_join** — PostgreSQL could not infer the type of the second parameter when the worker checked whether to recompute Elo. [Failed run](https://github.com/Agonetic/Vega-Sport/actions/runs/48195959106) · [fix](https://github.com/Agonetic/Vega-Sport/commit/0dd06a6178e8367447ea365f6e3a2e17fedd984d)

## `backend/tests/test_profiles.py`

- **test_first_seen_enrichment_due_and_fencing** *local*
- **test_direct_hydration_finishes_only_pending_job** *local*

## `backend/tests/test_read_ahead.py`

- **test_a_process_killed_leaves_its_jobs_a_minute_and_the_one_being_written_as_before** — After a hard stop, jobs waiting to be written stayed unavailable for five minutes. [Reported in #755](https://github.com/Agonetic/Vega-Sport/pull/755) · [fix](https://github.com/Agonetic/Vega-Sport/commit/f0599472a57178626542ec6150559e3acbc30ac6)
- **test_a_write_that_lasts_loses_none_of_the_jobs_after_it** — A long write let other reservations lapse, so the worker requested those jobs twice. [Reported in #755](https://github.com/Agonetic/Vega-Sport/pull/755) · [fix](https://github.com/Agonetic/Vega-Sport/commit/f0599472a57178626542ec6150559e3acbc30ac6)
- **test_nothing_is_asked_while_a_429_says_to_wait_not_even_the_calendar_held** — A calendar request still ran while the provider had asked the worker to wait. [Reported in #755](https://github.com/Agonetic/Vega-Sport/pull/755) · [fix](https://github.com/Agonetic/Vega-Sport/commit/f0599472a57178626542ec6150559e3acbc30ac6)

## `backend/tests/test_reep_audit_lot3_e2e.py`

- **test_pn102_degraded_reep_sync_logs_degraded_and_returns_nonzero**: backend/vega/panna/sync.py run_sync ~L915: 'identity_only' was used before assignment (UnboundLocalError); the condition was corrected ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/51657070691))

## `backend/tests/test_scoring_coherence_fixes.py`

- **test_pg_1_club_elo_runs_version_and_param_invalidation_in_elo_due_and_stale_rankings** — PostgreSQL could not infer the type of the second parameter when the worker checked whether to recompute Elo. [Failed run](https://github.com/Agonetic/Vega-Sport/actions/runs/48195959106) · [fix](https://github.com/Agonetic/Vega-Sport/commit/0dd06a6178e8367447ea365f6e3a2e17fedd984d)

## `backend/tests/test_snapshot_roles.py`

- **test_sealed_number_change_cannot_overwrite_a_non_date_key** — A change in a cup match number could replace a registered fixture key without review. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/e60f9e45fcf77305fbd79172d04ba85c246412d1)
- **test_35m_the_stored_rows_are_the_body_whose_digest_is_stored**: The edition route lost its body-digest tag; fixed in backend/api/src/routes/cups.mjs respond() (commit 6ff04f4f1a) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/45848724408))
- **test_35n_an_omitted_half_time_keeps_the_attested_one**: Same production defect: /api/cups/edition 304 contract restored in backend/api/src/routes/cups.mjs respond() (commit 6ff04f4f1a) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/45848724408))
- **test_35o_omitted_extra_time_and_shoot_out_are_kept_a_changed_full_time_beside_them_is_refused**: Same production defect: /api/cups/edition 304 contract restored in backend/api/src/routes/cups.mjs respond() (commit 6ff04f4f1a) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/45848724408))
- **test_sealed_final_can_age_out_but_cannot_return_as_a_second_match** — When a final score left the results window, an old date could be accepted as a second fixture. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/e60f9e45fcf77305fbd79172d04ba85c246412d1)
- **test_sealed_fixture_ignored_date_cannot_drive_future_writes** — The importer kept moving a sealed fixture after a new hold superseded the previous decision. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/e60f9e45fcf77305fbd79172d04ba85c246412d1)
- **test_sealed_copy_cannot_disappear_when_another_source_covers_it** — Automatic cleanup removed a sealed fixture when a second source began covering it. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/e60f9e45fcf77305fbd79172d04ba85c246412d1)

## `backend/tests/test_source_identity.py`

- **test_sportscore_routes_are_not_new_competition_identities** — A changed provider address was treated as a new competition identity and broke a uniqueness constraint. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/f7cd13f5afe132af8de86d235b84dc33f7e408e5)
- **test_sportscore_never_moves_a_key_or_replaces_a_historical_link** — The importer accepted a competition key already assigned to another or historical record. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/f7cd13f5afe132af8de86d235b84dc33f7e408e5)
- **test_standings_retry_only_attempts_the_selected_failed_scope_once** *local*

## `backend/tests/test_sportscore_standings.py`

- **test_reviewed_spellings_stay_bound_to_their_canonical_identities** *local*
- **test_35t_a_fourth_club_written_after_qualification_refuses_the_publication**: The new validator tag scheme broke the 304 contract; fixed in backend/api/src/data-versions.mjs answer() (commit 6ff04f4f1a) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/45848724408))

## `backend/tests/test_standings_phases.py`

- **test_43b_the_mixed_rows_are_not_served_nor_the_previous_season** — The fallback lost a valid prior-season table when there were no completed matches in the selected phase. [CI](https://github.com/Agonetic/Vega-Sport/actions/runs/52194687044/job/161402429277) · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/ced7b8f8c527ee7665f1185ae6e29d9ac7bff919)
- **test_43c_vega_table_of_the_edition_is_served_instead** — An empty set of played matches displaced the current edition’s valid standings. [CI](https://github.com/Agonetic/Vega-Sport/actions/runs/52194687044/job/161402429277) · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/ced7b8f8c527ee7665f1185ae6e29d9ac7bff919)

## `backend/tests/test_statement_statistics.py`

- **test_GH171_l_an_administrator_without_the_secure_mode_is_refused_before_anything_is_sent**: The CLI crashed before its refusal; the fix in backend/vega/store.py migrate() (commit 6ff04f4f1a) stops tracking an up-to-date map that needed owner privilege (inferred, the traceback is cut) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/45848724408))
- **test_GH171_m_an_administrator_under_the_group_s_settings_fails_cancels_and_retries_without_a_trace**: The CLI crashed before its refusal; the fix in backend/vega/store.py migrate() (commit 6ff04f4f1a) stops tracking an up-to-date map that needed owner privilege (inferred, the traceback is cut) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/45848724408))

## `backend/tests/test_store.py`

- **test_pitchapi_names_follow_current_unmerged_keys_only** — A name from an outdated provider link survived in the player records. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/1343b28bfdd755f3c637a0c339706783828389b5)
- **test_unchanged_lineup_accepts_late_spellings_in_one_write** — Fresh player spellings were missed when the lineup itself had not changed. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/1343b28bfdd755f3c637a0c339706783828389b5)

## `backend/tests/test_template_base.py`

- **test_C6_pr361_codex_disposable_db_guard_rejects_local_dev_db** — The database reset helper accepted names outside the disposable test databases. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/audits/2026-12-04/preuves/gh374-home-dependabot-pr373/EVIDENCE.md#L56-L57) · [fix](https://github.com/Agonetic/Vega-Sport/commit/3c8d5076cfcbdb5c799fdb0f5c9155c0bb1b9a10)
- **test_C6_only_a_suite_s_own_base_on_a_local_server** — A suite could replace an unrelated local database. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/audits/2026-12-04/preuves/gh374-home-dependabot-pr373/EVIDENCE.md#L56-L57) · [fix](https://github.com/Agonetic/Vega-Sport/commit/3c8d5076cfcbdb5c799fdb0f5c9155c0bb1b9a10)

## `backend/tests/test_transfermarkt.py`

- **test_p1_10_enqueue_q5_q6_quarantine_and_low_priority_fairness_ordering** — Quarantined clubs could enter the lookup queue and already-read profiles could displace unread ones. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/audits/2026-12-02/preuves/track-c-reep-hardening/EVIDENCE.md#L51-L52) · [fix](https://github.com/Agonetic/Vega-Sport/commit/72a63d97f217c34624db2d991a75da379c1ed667)

## `backend/tests/test_transfermarkt_absences.py`

- **test_59ap_a_duration_beyond_the_column_is_unknown_and_the_rest_written** — An out-of-range suspension length stopped imports for other players. [Local report](https://github.com/Agonetic/Vega-Sport/blob/c4a5225ec32fdecb46ae7f4950b9376a3e5d8c06/WORKLOG.md#L5-L7) · [fix](https://github.com/Agonetic/Vega-Sport/commit/c4a5225ec32fdecb46ae7f4950b9376a3e5d8c06)
- **test_59aq_a_write_the_base_refuses_fails_the_unit_and_the_reader_goes_on** — A rejected write stopped the reader instead of leaving just that player for retry. [Local report](https://github.com/Agonetic/Vega-Sport/blob/c4a5225ec32fdecb46ae7f4950b9376a3e5d8c06/WORKLOG.md#L5-L7) · [fix](https://github.com/Agonetic/Vega-Sport/commit/c4a5225ec32fdecb46ae7f4950b9376a3e5d8c06)
- **test_59aq_an_integrity_refusal_fails_the_unit_too** — An integrity error on one player could also stop the entire reader. [Local report](https://github.com/Agonetic/Vega-Sport/blob/c4a5225ec32fdecb46ae7f4950b9376a3e5d8c06/WORKLOG.md#L5-L7) · [fix](https://github.com/Agonetic/Vega-Sport/commit/c4a5225ec32fdecb46ae7f4950b9376a3e5d8c06)

## `backend/tests/test_transfermarkt_history.py`

- **test_35w_a_refused_refresh_keeps_the_accepted_list_served**: A held tag after a refused refresh got 200 not 304; fixed in backend/api/src/data-versions.mjs answer() current-tag path (commit 6ff04f4f1a) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/45848724408))
- **test_35y_an_omitted_move_is_served_as_absent_then_listed_again_with_its_trace**: A held tag after a refused refresh got 200 not 304; fixed in backend/api/src/data-versions.mjs answer() current-tag path (commit 6ff04f4f1a) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/45848724408))
- **test_35z_the_55_witness_transfers_are_served_through_refusals_and_a_partial_history**: A held tag after a refused refresh got 200 not 304; fixed in backend/api/src/data-versions.mjs answer() current-tag path (commit 6ff04f4f1a) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/45848724408))
- **test_p1_10_contract_does_not_supersede_on_quarantined_club** — A quarantined club could cause a valid contract to be superseded. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/audits/2026-12-02/preuves/track-c-reep-hardening/EVIDENCE.md#L45) · [fix](https://github.com/Agonetic/Vega-Sport/commit/72a63d97f217c34624db2d991a75da379c1ed667)

## `backend/tests/test_vague2_worker_optimisations.py`

- **test_VAGUE2_4_store_caches_bloat_free_assets_single_select_and_batched_family**: backend/vega/store.py Store.entity: save_family issued 32 resolve selects against a budget of 18; the locked row and provider_ids reads were combined, a real regression caught by the guard ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/46723155847))
- **test_VAGUE2_16_edition_wide_zero_support_expands_player_refresh**: Traceback shows psycopg 'incomplete placeholder' at preview_insights.py:345 (ATTACKING_ZONES_SQL); the fix doubles the bare '%' in backend/vega/preview_insights.py ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47830639609))
- **test_VAGUE2_2_calc_process_selective_dirty_and_skip_locked** — The preview calculation passed a bare % to psycopg. A refresh raised an error before publishing the new data. [Failed run](https://github.com/Agonetic/Vega-Sport/actions/runs/47830639609) · [fix](https://github.com/Agonetic/Vega-Sport/commit/d7b56881c6ee4abebc74c3c9411b4a09dd0f6b28)
- **test_VAGUE2_13_stopped_shutdown_releases_job_and_preserves_watch** — Stopping a worker could lose a reserved job or discard the live match watch. [Local report](https://github.com/Agonetic/Vega-Sport/blob/4118b67b0d94bfa2110198abc10e24219f70be5f/WORKLOG.md#L15-L16) · [fix](https://github.com/Agonetic/Vega-Sport/commit/4118b67b0d94bfa2110198abc10e24219f70be5f)
- **test_VAGUE2_14_concurrent_asset_insert_retries_lookup** — When two writers added the same asset, the second writer could miss the newly inserted row. [Local report](https://github.com/Agonetic/Vega-Sport/blob/4118b67b0d94bfa2110198abc10e24219f70be5f/WORKLOG.md#L15-L16) · [fix](https://github.com/Agonetic/Vega-Sport/commit/4118b67b0d94bfa2110198abc10e24219f70be5f)
- **test_VAGUE2_15_award_watermark_deferred_until_due_years_complete** — The worker marked the awards pass complete while some years still needed recalculation. [Local report](https://github.com/Agonetic/Vega-Sport/blob/4118b67b0d94bfa2110198abc10e24219f70be5f/WORKLOG.md#L15-L16) · [fix](https://github.com/Agonetic/Vega-Sport/commit/4118b67b0d94bfa2110198abc10e24219f70be5f)
- **test_VAGUE2_17_wikidata_chunks_preserve_partial_progress_on_timeout** — One slow Wikidata request discarded progress on the other clubs or stadiums. [Local report](https://github.com/Agonetic/Vega-Sport/blob/4118b67b0d94bfa2110198abc10e24219f70be5f/WORKLOG.md#L15-L16) · [fix](https://github.com/Agonetic/Vega-Sport/commit/4118b67b0d94bfa2110198abc10e24219f70be5f)
- **test_VAGUE2_18_keepalive_pool_closes_unread_redirect_and_error_bodies** — The downloader returned unread responses to the connection pool and could reuse the wrong response. [Local report](https://github.com/Agonetic/Vega-Sport/blob/4118b67b0d94bfa2110198abc10e24219f70be5f/WORKLOG.md#L15-L16) · [fix](https://github.com/Agonetic/Vega-Sport/commit/4118b67b0d94bfa2110198abc10e24219f70be5f)

## `backend/tests/test_worker.py`

- **test_a_failing_model_waits_an_hour_instead_of_every_round**: backend/vega/worker.py elo_due(): the same 42P18 error in the elo due step scheduled a retry; the cast fix is the production change ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/48195959106))
- **test_match_lifecycle_from_calendar_to_correction**: The lifecycle fetch returned no row because the refresh raised on the bare '%' in backend/vega/preview_insights.py; fix doubles it (inferred from the shared refresh error) ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47830639609))
- **test_profile_key_rebound_after_claim_and_lost_lease** — Replacing a profile key after a worker claimed it could leave the job leased. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/9c07a9cce62d4a4f238f974c6d5d4cd46307da26)
- **test_missing_profile_key_releases_lease_and_retries_when_restored** — A missing profile key left a lease behind and blocked the next attempt. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/9c07a9cce62d4a4f238f974c6d5d4cd46307da26)
- **test_stale_and_active_profiles_do_not_starve_due_work** — Stale and already active profile work took precedence over a job that was actually due. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/9c07a9cce62d4a4f238f974c6d5d4cd46307da26)
- **test_profile_dangling_current_alias_on_merged_player** — A merged player’s obsolete alias still triggered a provider request. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/9c07a9cce62d4a4f238f974c6d5d4cd46307da26)
- **test_profile_key_reassigned_while_waiting_for_provider** — A key reassigned during a provider request left the old job leased after the response. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/9c07a9cce62d4a4f238f974c6d5d4cd46307da26)
- **test_a_removed_league_already_in_the_base_is_purged**: backend/vega/preview_insights.py heatmap SQL had a bare '%' modulo that psycopg rejects, so the refresh raised and no agg rows were written (inferred from the same run's refresh error); fixed with '%%' at ~L142 ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47830639609))
- **test_W11_daily_work_due_respects_daily_steps_backoff_and_ignores_probable_only**: backend/vega/worker.py elo_due() line ~331: 'could not determine data type of parameter $2' (42P18); the cast fix in that query is the production change ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/48195959106))
- **test_a_stumble_as_the_provider_comes_back_loses_no_match** — One bad response or deadlock after a provider outage stopped the worker watching the match. [Reported in #757](https://github.com/Agonetic/Vega-Sport/pull/757) · [fix](https://github.com/Agonetic/Vega-Sport/commit/98782ce712094be9fec746b3af5cbf16628e0061)
- **test_a_match_the_provider_hangs_on_costs_the_others_ten_seconds_a_try** — Repeated long waits for a single match blocked other results. [Reported in #757](https://github.com/Agonetic/Vega-Sport/pull/757) · [fix](https://github.com/Agonetic/Vega-Sport/commit/98782ce712094be9fec746b3af5cbf16628e0061)
- **test_daily_refreshes_stale_projections_without_duplicate_pass** — The daily pass skipped stale forecasts after a round amendment when no new round closed. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/9ab7a5ce9e5dd7645e1cc32685a9e5ca72b6425d)

## `tests/award-player-summary.test.mjs`

- **An archived comparison only uses games prior to the snapshot day** — An archived award comparison included later games and games without a valid date. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/dfd3190cbc71ef5a2920ceb11caed7595e54cf96)
- **the award's player is read as the player's page reads them, without naming a publication** — The award page added a publication parameter that the same player’s profile did not send. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/3933d7ebe64ac7d3e80589237972846cf31b2862)

## `tests/club-dossier-reads.test.mjs`

- **GH138-a/b: 42 fixtures, two pages: one read per page with both families, the dossier the separate reads gave**: dashboard/frontend/src/i18n/engine.js and extra-registry.js imported the bundler-only '#i18n-loader' specifier, which Node (SSR, tests) cannot resolve; now './messages-loader.js' ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47888300278))
- **GH138-c: 60 fixtures, the first two pages to come only: three reads, every page and fixture**: dashboard/frontend/src/i18n/engine.js line 5: '#i18n-loader' unresolvable outside the bundler; changed to './messages-loader.js' ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47888300278))
- **GH138-d: a club with matches to come only, read pinned to the publication**: dashboard/frontend/src/i18n/engine.js line 5: '#i18n-loader' unresolvable in Node; changed to './messages-loader.js' ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47888300278))
- **GH138-e: an oversized combined page reloads both complete reads**: dashboard/frontend/src/i18n/engine.js line 5: '#i18n-loader' unresolvable in Node; changed to './messages-loader.js' ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47888300278))
- **GH139-j: the next six matches keep the club read's forecasts, in the 413 fallback too**: dashboard/frontend/src/i18n/engine.js line 5: '#i18n-loader' unresolvable in Node; changed to './messages-loader.js' ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47888300278))

## `tests/club-league-cohort.test.mjs`

- **one read of the league's matches gives the cohort read club by club**: dashboard/frontend/src/i18n/engine.js line 5: '#i18n-loader' unresolvable in Node; changed to './messages-loader.js' ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47888300278))
- **a club's league is its domestic competition with most matches played**: dashboard/frontend/src/i18n/engine.js line 5: '#i18n-loader' unresolvable in Node; changed to './messages-loader.js' ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47888300278))
- **the finished matches alone give the same cohort** — The translation loader could only be resolved by the bundler. A direct import failed before the comparison ran. [Failed run](https://github.com/Agonetic/Vega-Sport/actions/runs/47888300278) · [fix](https://github.com/Agonetic/Vega-Sport/commit/c556d0e64bfb257d9f8d5bd9d59babfbd7c25132)
- **the league's matches name no publication where the API validates them by their version** — The translation loader could only be resolved by the bundler. A direct import failed before the comparison ran. [Failed run](https://github.com/Agonetic/Vega-Sport/actions/runs/47888300278) · [fix](https://github.com/Agonetic/Vega-Sport/commit/c556d0e64bfb257d9f8d5bd9d59babfbd7c25132)
- **the page's read of a club is recognised before its comparisons start** — The translation loader could only be resolved by the bundler. A direct import failed before the comparison ran. [Failed run](https://github.com/Agonetic/Vega-Sport/actions/runs/47888300278) · [fix](https://github.com/Agonetic/Vega-Sport/commit/c556d0e64bfb257d9f8d5bd9d59babfbd7c25132)
- **the same publication is read once, whoever asks** — The translation loader could only be resolved by the bundler. A direct import failed before the comparison ran. [Failed run](https://github.com/Agonetic/Vega-Sport/actions/runs/47888300278) · [fix](https://github.com/Agonetic/Vega-Sport/commit/c556d0e64bfb257d9f8d5bd9d59babfbd7c25132)

## `tests/club-player-lcp-perf.test.mjs`

- **PlayerLevelStatus returns null while loading (zero CLS above player hero) and keeps error/outside messages** — A loading message took up space above the player profile and moved the content when it disappeared. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/de867f0e64e259e802491d5eafb2416ab89970ce)

## `tests/compact-reads.test.mjs`

- **opening one directory page makes one bounded request and forwards cancellation** *local*
- **an advertised API failure never falls back to downloading partitions** *local*

## `tests/competition-standings.test.mjs`

- **venue tables credit only the selected side, including clubs with zero home games** — A venue table credited matches played on the opposite side. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/e345a6d85a793bc56fd9b8e1416f04fdcc1f3cc1)
- **form counts each club's newest valid results independently, ignoring postponed and duplicate games** — The form table counted the wrong results when each club had played on different dates. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/e345a6d85a793bc56fd9b8e1416f04fdcc1f3cc1)

## `tests/compile-cache.test.mjs`

- **CC4: a folder that cannot be written: compiled all the same** — An unwritable cache directory stopped the component tests from running. [Reported in #675](https://github.com/Agonetic/Vega-Sport/pull/675) · [fix](https://github.com/Agonetic/Vega-Sport/commit/6b4ce7bd466160c058e3385de0e4fe215c6f2dd0)

## `tests/duel-impact.test.mjs`

- **paired fixture record separates wins, losses and ties and rejects unmatched rows** *local*

## `tests/e2e/directory-hydration.e2e.mjs`

- **directory-hydration.e2e.mjs** — The ranking rendered different figures on the server and in the browser in English and German. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/audits/2026-12-06/preuves/gh443-directory-hydration/EVIDENCE.md#L96-L115) · [fix](https://github.com/Agonetic/Vega-Sport/commit/6209075ee44182574707d67ce540b7d42d9b6ed9)

## `tests/e2e/entity-hydration.e2e.mjs`

- **entity-hydration.e2e.mjs** — The server and the browser drew different top bars on player, club and match pages. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/WORKLOG.md#L61-L68) · [fix](https://github.com/Agonetic/Vega-Sport/commit/fc857876c72e466eef65609513ff57e8bfdbe08f)

## `tests/e2e/match-xg.e2e.mjs`

- **match-xg.e2e.mjs** — The browser check caught a match page that had lost the chances view. [Reported in #634](https://github.com/Agonetic/Vega-Sport/pull/634) · [fix](https://github.com/Agonetic/Vega-Sport/commit/59c9603023cec56630b1e1fa51dcbb51c10feb88)

## `tests/europe-pool.test.mjs`

- **a club's level is its Elo, for pool clubs and the others**: dashboard/frontend/src/i18n/engine.js line 5: '#i18n-loader' unresolvable in Node; changed to './messages-loader.js' ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47888300278))
- **a player's comparable-level clubs come from the pool's clubs and levels, without a match**: dashboard/frontend/src/i18n/engine.js line 5: '#i18n-loader' unresolvable in Node; changed to './messages-loader.js' ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47888300278))
- **team physical metrics compute per-match km/m averages in both club-scout and europe-pool with scarce guard** — The translation loader could only be resolved by the bundler. A direct import failed before the comparison ran. [Failed run](https://github.com/Agonetic/Vega-Sport/actions/runs/47888300278) · [fix](https://github.com/Agonetic/Vega-Sport/commit/c556d0e64bfb257d9f8d5bd9d59babfbd7c25132)

## `tests/explorer.test.mjs`

- **provider media allows only HTTPS CDN images, read through the image route, and escapes names and attributes** *local*
- **all thirteen live families use the match routes and preserve a successful null response** *local*
- **a configured backend failure does not trigger another read or send an API credential** *local*

## `tests/gh394-speed-frontend.test.mjs`

- **SP-6: summarizeEuropeMatches + buildEuropePoolFromSummary produce consistent club ranks, xPts and metrics**: dashboard/frontend/src/i18n/engine.js line 5: '#i18n-loader' unresolvable in Node; changed to './messages-loader.js' ([run](https://github.com/Agonetic/Vega-Sport/actions/runs/47888300278))

## `tests/gh409-live-schedule-brackets.test.mjs`

- **BH-02: Home ahead() excludes postponed/canceled/abandoned/awarded** — The home page listed postponed, cancelled, abandoned or awarded matches as upcoming. [Local report](https://github.com/Agonetic/Vega-Sport/blob/e53358b4f4dbfd8270a66f17f65616f3463c9b5b/WORKLOG.md#L6-L22) · [fix](https://github.com/Agonetic/Vega-Sport/commit/e53358b4f4dbfd8270a66f17f65616f3463c9b5b)
- **BH-03 & BH-01b: liveFeed omits kickoff on unplayed abandoned** — A match abandoned before kickoff still showed a kickoff event. [Local report](https://github.com/Agonetic/Vega-Sport/blob/e53358b4f4dbfd8270a66f17f65616f3463c9b5b/WORKLOG.md#L6-L22) · [fix](https://github.com/Agonetic/Vega-Sport/commit/e53358b4f4dbfd8270a66f17f65616f3463c9b5b)
- **BH-05: inferRounds infers UEFA League Phase J6..J8 alongside Qualifying, blocks postponed/reverse swap, and localizes Qualifying** — Qualifying matches interfered with assigning league-phase matchdays in European competitions. [Local report](https://github.com/Agonetic/Vega-Sport/blob/e53358b4f4dbfd8270a66f17f65616f3463c9b5b/WORKLOG.md#L6-L22) · [fix](https://github.com/Agonetic/Vega-Sport/commit/e53358b4f4dbfd8270a66f17f65616f3463c9b5b)
- **BH-06: defaultMatchday picks in-progress J15 over sparse advance J23, and matchdayGroups falls back to match.round_name** — A single future fixture could pull the schedule away from the round being played. [Local report](https://github.com/Agonetic/Vega-Sport/blob/e53358b4f4dbfd8270a66f17f65616f3463c9b5b/WORKLOG.md#L6-L22) · [fix](https://github.com/Agonetic/Vega-Sport/commit/e53358b4f4dbfd8270a66f17f65616f3463c9b5b)
- **BH-07: completeFixtures normalizes hyphenated native seasons 2026-2027 -> 2026/2027 before calling /api/fixtures/season** — Fixtures for seasons written with a hyphen were requested with an invalid season identifier. [Local report](https://github.com/Agonetic/Vega-Sport/blob/e53358b4f4dbfd8270a66f17f65616f3463c9b5b/WORKLOG.md#L6-L22) · [fix](https://github.com/Agonetic/Vega-Sport/commit/e53358b4f4dbfd8270a66f17f65616f3463c9b5b)
- **BH-08: Knockout brackets resolve Copa Libertadores prefixed stages and native penalty shootout winners/champions** — The knockout bracket missed prefixed rounds and could lose the winner of a penalty shootout. [Local report](https://github.com/Agonetic/Vega-Sport/blob/e53358b4f4dbfd8270a66f17f65616f3463c9b5b/WORKLOG.md#L6-L22) · [fix](https://github.com/Agonetic/Vega-Sport/commit/e53358b4f4dbfd8270a66f17f65616f3463c9b5b)
- **GH409-R2-1: inferRounds handles Astra #1 (12-day gap) and Fable #7 (2-day gap) before J4, plus UEFA league-phase label inheritance** — A gap of two or twelve days could cause the next group of European fixtures to be assigned the wrong round. [Local report](https://github.com/Agonetic/Vega-Sport/blob/e53358b4f4dbfd8270a66f17f65616f3463c9b5b/WORKLOG.md#L6-L22) · [fix](https://github.com/Agonetic/Vega-Sport/commit/e53358b4f4dbfd8270a66f17f65616f3463c9b5b)
- **GH409-R2-2: defaultMatchday resists sparse J23 when J14 is complete (J15 not started) and ignores canceled/postponed old rounds** — A sparse later round displaced the next full round even after the previous one had ended. [Local report](https://github.com/Agonetic/Vega-Sport/blob/e53358b4f4dbfd8270a66f17f65616f3463c9b5b/WORKLOG.md#L6-L22) · [fix](https://github.com/Agonetic/Vega-Sport/commit/e53358b4f4dbfd8270a66f17f65616f3463c9b5b)
- **GH409-R2-3: lineupsBeforeKickoff returns false for awarded, and normalizeOpenCup -> combineCupLegs restores full Libertadores bracket** — An awarded match could show pre-match lineups, and a cup draw could lose part of its bracket. [Local report](https://github.com/Agonetic/Vega-Sport/blob/e53358b4f4dbfd8270a66f17f65616f3463c9b5b/WORKLOG.md#L6-L22) · [fix](https://github.com/Agonetic/Vega-Sport/commit/e53358b4f4dbfd8270a66f17f65616f3463c9b5b)

## `tests/home-first-image.test.mjs`

- **in the page's HTML they do not wait to be seen, nor pass in front of the styles** — The home page fetched two crests ahead of styles and delayed the first paint. [Reported in #756](https://github.com/Agonetic/Vega-Sport/pull/756) · [fix](https://github.com/Agonetic/Vega-Sport/commit/f2d5efc56438cc55472151ea5fe5a521b9bc132a)

## `tests/i18n-core.test.mjs`

- **I18N-11: zero-bloat detail i18n JSON packs have 100% parity, zero missing static keys, and strict server-only boundary** *local*

## `tests/live-first.test.mjs`

- **C4 a read of the script that hangs or fails holds nothing** — Several callers waiting on a stalled score request could each start a replacement. They now share the fallback and may cancel independently. [CI 1](https://github.com/Agonetic/Vega-Sport/actions/runs/52001967300/job/160784217417) · [CI 2](https://github.com/Agonetic/Vega-Sport/actions/runs/52042997253/job/160915981223) · [CI 3](https://github.com/Agonetic/Vega-Sport/actions/runs/52060915781/job/160973586742) · [fix](https://github.com/Agonetic/Vega-Sport/pull/800)

## `tests/lot1c-ssr-seo.test.mjs`

- **LOT1C-6: actor bootstrap handles multi-page pagination without seeding page 1 as complete** — The server treated the first page of a player’s matches as the complete season. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/audits/2026-11-29/preuves/lot1c-ssr-seo/EVIDENCE.md#L31-L33) · [fix](https://github.com/Agonetic/Vega-Sport/commit/cfcb409bccc2edf5b78b8388bf04e3985383db8d)
- **LOT1C-7: og-cards follows shared mediaInitials contract and official Media sizes (96/64)** — Share cards used different initials and badge sizes from the site. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/audits/2026-11-29/preuves/lot1c-ssr-seo/EVIDENCE.md#L31-L34) · [fix](https://github.com/Agonetic/Vega-Sport/commit/cfcb409bccc2edf5b78b8388bf04e3985383db8d)
- **LOT1C-8: match JSON-LD startDate uses ISO timeUtc directly without double date prefix** — A date was added twice to the event start time seen by search engines. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/audits/2026-11-29/preuves/lot1c-ssr-seo/EVIDENCE.md#L31-L35) · [fix](https://github.com/Agonetic/Vega-Sport/commit/cfcb409bccc2edf5b78b8388bf04e3985383db8d)
- **LOT1C-9: prepareEntityBootstrap reuses optimistic read in 1 RTT** — The first render unnecessarily asked for the same entity twice. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/audits/2026-11-29/preuves/lot1c-ssr-seo/EVIDENCE.md#L31-L36) · [fix](https://github.com/Agonetic/Vega-Sport/commit/cfcb409bccc2edf5b78b8388bf04e3985383db8d)
- **LOT1C-10: player season grade stays separate from power ranking score** — The share card used a ranking score as the season grade. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/audits/2026-11-29/preuves/lot1c-ssr-seo/EVIDENCE.md#L31-L37) · [fix](https://github.com/Agonetic/Vega-Sport/commit/cfcb409bccc2edf5b78b8388bf04e3985383db8d)
- **LOT1C-11: season summaries count strictly finished matches and include finished fixtures without detail records** — Season summaries counted ongoing matches and missed finished games listed as fixtures. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/audits/2026-11-29/preuves/lot1c-ssr-seo/EVIDENCE.md#L31-L38) · [fix](https://github.com/Agonetic/Vega-Sport/commit/e3fe37f1c6afefa58eeb3a12639da2a45bf95335)
- **LOT1C-12: unobserved player stats stay null (matching seasonMetric) while observed 0 stays 0** — Missing player statistics were reported as observed zeroes. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/audits/2026-11-29/preuves/lot1c-ssr-seo/EVIDENCE.md#L31-L39) · [fix](https://github.com/Agonetic/Vega-Sport/commit/9016b8c572a23e54d05880a229d5d2fe28877de6)

## `tests/match-layout-reserve.test.mjs`

- **a held place outlasts the wait's limit while its reads are still out** — While a request was outstanding, its reserved space collapsed and the match page jumped. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/WORKLOG.md#L145-L147) · [fix](https://github.com/Agonetic/Vega-Sport/commit/26e39478aa7c63c526990c0ab393384893a03837)
- **the preview waits for its insights, which decide how its style card opens; the strip does not** — The upcoming-match style card opened on the wrong tab when the preview arrived before the insights. [Local report](https://github.com/Agonetic/Vega-Sport/blob/231dc0316adb360d22ea20330a8eacf7a5a64af9/WORKLOG.md#L102-L107) · [fix](https://github.com/Agonetic/Vega-Sport/commit/231dc0316adb360d22ea20330a8eacf7a5a64af9)
- **the finished match's figures hold their fifth tile's place while the events load** — When the fifth statistics tile arrived late, it moved the four tiles already on the match page. [Local report](https://github.com/Agonetic/Vega-Sport/blob/231dc0316adb360d22ea20330a8eacf7a5a64af9/WORKLOG.md#L102-L107) · [fix](https://github.com/Agonetic/Vega-Sport/commit/231dc0316adb360d22ea20330a8eacf7a5a64af9)
- **what both the page and the on-demand preview load brings no component and no CSS module** — A shared component changed stylesheet order and made the leaders’ cards lose their side borders. [Local report](https://github.com/Agonetic/Vega-Sport/blob/231dc0316adb360d22ea20330a8eacf7a5a64af9/WORKLOG.md#L102-L107) · [fix](https://github.com/Agonetic/Vega-Sport/commit/231dc0316adb360d22ea20330a8eacf7a5a64af9)

## `tests/match-preview-table.test.mjs`

- **T2 a result-derived table of a split league is withheld** — The match preview displayed a result-derived league table that was misleading after the league split. [Review on #263](https://github.com/Agonetic/Vega-Sport/pull/263#discussion_r4721560045) · [fix](https://github.com/Agonetic/Vega-Sport/commit/f856ef3f81a95743dd00817d36901b0adda077ab)

## `tests/remote-match.test.mjs`

- **a temporary match-family failure is kept, and nothing else is asked** *local*
- **a relational manifest still attempts the native family after a failed status check** *local*

## `tests/season-dashed.test.mjs`

- **a two-year season written with a hyphen is the site's season** — Two-year seasons supplied with a hyphen were passed on in a format the API rejected. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/WORKLOG.md#L117-L123) · [fix](https://github.com/Agonetic/Vega-Sport/commit/5b5b3426e37cc61423c658aa2f76befa2c06b226)
- **a league's rounds, round and race are asked with the site's season** — A league’s rounds failed to load for a season supplied with a hyphen. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/WORKLOG.md#L117-L123) · [fix](https://github.com/Agonetic/Vega-Sport/commit/5b5b3426e37cc61423c658aa2f76befa2c06b226)
- **a league's fates are asked with the site's season** — The site never requested the league outcomes for seasons supplied with a hyphen. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/WORKLOG.md#L117-L123) · [fix](https://github.com/Agonetic/Vega-Sport/commit/5b5b3426e37cc61423c658aa2f76befa2c06b226)

## `tests/season-fixtures.test.mjs`

- **GH129-g a family absent: its own route is asked, once, and nothing else** — A missing match statistic triggered a second request to an unrelated archive endpoint. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/12d77f43722237ceb51b55239a15abf69d20e410)

## `tests/sportscore-standings.test.mjs`

- **Argentina and Portugal use the current SportScore competition slugs** — The standings importer used outdated competition addresses for Argentina and Portugal. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/9858477535c9e8e0dd2e4210ab27cc25f214c7db)

## `tests/vega-native-ids.test.mjs`

- **GH305-c: normalizeHomeState accepts l_v/t_v/p_v native IDs and still drops malformed IDs** — Saved preferences silently lost leagues, teams and players with native IDs. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/audits/2026-11-29/preuves/gh305-players-replacements/EVIDENCE.md#L63-L68) · [fix](https://github.com/Agonetic/Vega-Sport/commit/69a4ece9b69129f79eb737261766a7bc58b5a91c)
- **GH305-c: loadPlayerHonours, loadDisciplineByMatch, loadPlayerSeason, and competition fixtures accept v\d{7} IDs** — The site skipped valid requests for honours, discipline and fixtures. [Local report](https://github.com/Agonetic/Vega-Sport/blob/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f/docs/audits/2026-11-29/preuves/gh305-players-replacements/EVIDENCE.md#L63-L68) · [fix](https://github.com/Agonetic/Vega-Sport/commit/69a4ece9b69129f79eb737261766a7bc58b5a91c)

## `tests/withdrawal.test.mjs`

- **L1 signed in: stopped at once, the refund said, the receipt sent with its time, the team told** — The withdrawal receipt omitted the reply address for subscription support. *local* · [replayed fix](https://github.com/Agonetic/Vega-Sport/commit/f48eeebd37d5eae0ebd36d212bd3836e3b0e527f)
