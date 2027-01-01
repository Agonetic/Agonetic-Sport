-- vega:brief-lock
-- 1 Jan 2027: how many different players, clubs and matches an account was given by the MCP server, so that a program cannot
-- copy the data through it. Failure modes: backend/account/FAILURE_MODES.md, section 18 (P9 to P12).
SET LOCAL lock_timeout = '3s';

-- One row per account and day (UTC), kept until the month ends. `seen`: 4,096 places (RECORD_MARKS), one taken by each
-- record under a hash that differs from one account to the next. Their number says how many; which, nobody can read there:
-- several records share each place.
CREATE TABLE account.mcp_records (
  account_id text NOT NULL REFERENCES account.accounts ON DELETE CASCADE,
  day date NOT NULL,
  seen bit(4096) NOT NULL,
  PRIMARY KEY (account_id, day)
);

GRANT SELECT, INSERT, UPDATE, DELETE ON account.mcp_records TO vega_account;
