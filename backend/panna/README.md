# PannaData's own tables (`backend/panna`)

The schemas `panna`, `panna_data` and `panna_admin`, the login `vega_v2_panna` and the way to remove them. GitHub #278,
Linear VI-177. Rules and failure modes: [FAILURE_MODES.md](FAILURE_MODES.md), which the migrations and the store cite.

The loader that filled these tables (`python3 -m panna`: probe, run, retry, verify, pilot) left the repository on 27
December 2026: nothing launched it since the daily synchronisation (`backend/vega/panna`) writes PannaData straight into
`core`. Its code, its commands and its measurements are in the history:
[backend/panna at f48eeebd](https://github.com/Agonetic/Agonetic-Sport/tree/f48eeebd/backend/panna).

## What stays in service

- `sql/` holds five applied migrations, so immutable. With SSM `/vega/v2/panna-deploy` on `on`, a Deploy creates
  `/vega/v2/password-panna` and `/vega/v2/panna-database-url`, applies them and sets the login (4 connections, insert and
  read only). They are recorded with their SHA-256 in `panna_admin.applied`; other bytes stop the migrate task
  (`PANNA_SQL_CHANGED`).
- `core.match_score_selections` (`backend/sql/186_match_score_observations.sql`) names the half-time pair that governs a
  match: `Store.save_matches` neither writes nor compares its two cells.
- To undo one published pair, the owner runs `SELECT panna.revert_score_application(<application id>, '<who>')`; the
  applications are in `panna.canonical_applications`. The cells go back to what the publication found.

## Rollback

Set `/vega/v2/panna-deploy` to `off` (not deleted) and run a Deploy: it passes `Panna=false`, so the
migrate task no longer gets the login's password. Then, as the owner, run `backend/panna/ROLLBACK.sql`: it revokes the
group's rights on `core` (S1), then drops `panna`, `panna_data`, `panna_admin` (with them S1's application receipts,
`panna.canonical_applications`, and identity reviews, `panna.identity_reviews`) and, unless another database of the
server still uses them, the two roles. S1's business data stays in `core`: the three tables and their rows, a
published pair, the Opta key and the provider value `opta`. The next Deploys leave the roles dropped while the switch
stays `off`. Nothing of the football schemas references them.
