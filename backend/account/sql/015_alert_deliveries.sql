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
-- After the sender forgets the key, an unknown result cannot safely be retried or called a success.
ALTER TABLE account.alert_finds
  ADD COLUMN delivery_id uuid REFERENCES account.alert_deliveries ON DELETE SET NULL,
  ADD COLUMN delivery_unconfirmed boolean NOT NULL DEFAULT false;
CREATE INDEX alert_delivery_finds ON account.alert_finds (delivery_id) WHERE delivery_id IS NOT NULL;

-- Keep the remaining allowance on upgrade. All the finds in one e-mail were stamped in one transaction.
INSERT INTO account.alert_deliveries (account_id, mailed_at)
SELECT DISTINCT account_id, mailed_at FROM account.alert_finds WHERE mailed_at > now() - interval '24 hours';

-- The previous store can still acknowledge a batch after this snapshot and before the account stack switches.
-- It stamps all its finds with one transaction time under the account lock. A reserved send already has a receipt.
CREATE FUNCTION account.record_legacy_alert_mail() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
  INSERT INTO account.alert_deliveries (account_id, mailed_at)
  SELECT NEW.account_id, NEW.mailed_at
  WHERE NOT EXISTS (
    SELECT 1 FROM account.alert_deliveries WHERE account_id = NEW.account_id AND mailed_at = NEW.mailed_at
  );
  RETURN NULL;
END;
$$;
REVOKE ALL ON FUNCTION account.record_legacy_alert_mail() FROM PUBLIC;
CREATE TRIGGER record_legacy_alert_mail AFTER UPDATE OF mailed_at ON account.alert_finds
FOR EACH ROW WHEN (OLD.delivery_id IS NULL AND OLD.mailed_at IS NULL AND NEW.mailed_at IS NOT NULL)
EXECUTE FUNCTION account.record_legacy_alert_mail();
