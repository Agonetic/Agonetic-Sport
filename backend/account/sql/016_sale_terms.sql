-- vega:online
-- One copy per edition of the public text shown at checkout. Only the subscription at
-- Stripe names the edition a buyer accepted. A later checkout cannot replace its text.
SET LOCAL lock_timeout = '3s';

CREATE TABLE account.sale_terms (
  edition text PRIMARY KEY CHECK (edition ~ '^[0-9a-f]{64}$'),
  lines jsonb NOT NULL CHECK (jsonb_typeof(lines) = 'array' AND jsonb_array_length(lines) >= 5)
);
GRANT SELECT, INSERT ON account.sale_terms TO vega_account;
