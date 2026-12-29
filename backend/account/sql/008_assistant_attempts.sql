-- vega:brief-lock
-- Trial spend outlives a change of plan or an erasure. No account data belongs here.
SET LOCAL lock_timeout = '3s';

CREATE TABLE account.assistant_trial_days (
  day date PRIMARY KEY,
  reserved integer NOT NULL CHECK (reserved >= 0)
);

-- A database that ran 006 alone has no split between paid and free billed
-- refunds. Keep the conservative upper bound for that one UTC day only.
INSERT INTO account.assistant_trial_days (day, reserved)
SELECT day, sum(trials + refunds)
FROM account.assistant_usage
WHERE day = (statement_timestamp() AT TIME ZONE 'UTC')::date
GROUP BY day;

-- No messages or model output. A null result is an outstanding question.
-- Each receipt belongs to exactly one daily usage row and follows its erasure.
CREATE TABLE account.assistant_attempts (
  account_id text NOT NULL,
  attempt_id uuid NOT NULL DEFAULT gen_random_uuid(),
  day date NOT NULL,
  is_trial boolean NOT NULL,
  refunded boolean,
  PRIMARY KEY (account_id, attempt_id),
  FOREIGN KEY (account_id, day) REFERENCES account.assistant_usage
    ON UPDATE CASCADE ON DELETE CASCADE
);
CREATE INDEX assistant_attempts_day ON account.assistant_attempts (account_id, day);

GRANT SELECT, INSERT, UPDATE ON account.assistant_trial_days, account.assistant_attempts TO vega_account;
