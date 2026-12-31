-- vega:brief-lock
-- One receipt a question, so that closing it twice counts once: no message, no model output.
-- `refunded`: null while the question is open. Each receipt belongs to one daily usage row and follows its erasure.
SET LOCAL lock_timeout = '3s';

CREATE TABLE account.assistant_attempts (
  account_id text NOT NULL,
  attempt_id uuid NOT NULL DEFAULT gen_random_uuid(),
  day date NOT NULL,
  refunded boolean,
  PRIMARY KEY (account_id, attempt_id),
  FOREIGN KEY (account_id, day) REFERENCES account.assistant_usage
    ON UPDATE CASCADE ON DELETE CASCADE
);
CREATE INDEX assistant_attempts_day ON account.assistant_attempts (account_id, day);

GRANT SELECT, INSERT, UPDATE ON account.assistant_attempts TO vega_account;
