-- vega:brief-lock
-- The match a free account opened this week, whole (docs/COMPTES_SITE.md section 16): one row an account, the last choice.
-- A choice holds seven days; the store compares the dates.
SET LOCAL lock_timeout = '3s';

CREATE TABLE account.weekly_matches (
  account_id text PRIMARY KEY REFERENCES account.accounts ON DELETE CASCADE,
  match_id text NOT NULL CHECK (match_id ~ '^m_([A-Za-z0-9]{6}|v[0-9]{7})$'),
  opened_at timestamptz NOT NULL DEFAULT now()
);
GRANT SELECT, INSERT, UPDATE (match_id, opened_at) ON account.weekly_matches TO vega_account;
