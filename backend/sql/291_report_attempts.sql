-- vega:brief-lock
-- Preserve the rolling hour across restarts. NULL means the previous reader's
-- accepted read times still supply the initial lower bound.
SET LOCAL lock_timeout = '3s';

ALTER TABLE ops.transfermarkt_state ADD COLUMN report_attempts timestamptz[];
