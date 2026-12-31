-- Count a single e-mail independently of the alerts it mentions. No address, title or player survives deletion.
-- An account erasure leaves only an anonymous place in the sender's 24-hour allowance.
SET LOCAL lock_timeout = '3s';

CREATE TABLE account.alert_deliveries (
  delivery_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  account_id text REFERENCES account.accounts ON DELETE SET NULL,
  mailed_at timestamptz NOT NULL DEFAULT now(),
  retry_at timestamptz
);
GRANT SELECT, INSERT, UPDATE, DELETE ON account.alert_deliveries TO vega_account;

-- A pending e-mail has a fixed set of finds, even if the acknowledgement is lost and new finds arrive.
ALTER TABLE account.alert_finds ADD COLUMN delivery_id uuid REFERENCES account.alert_deliveries ON DELETE SET NULL;
CREATE INDEX alert_delivery_finds ON account.alert_finds (delivery_id) WHERE delivery_id IS NOT NULL;

-- Keep the remaining allowance on upgrade. All the finds in one e-mail were stamped in one transaction.
INSERT INTO account.alert_deliveries (account_id, mailed_at)
SELECT DISTINCT account_id, mailed_at FROM account.alert_finds WHERE mailed_at > now() - interval '24 hours';
