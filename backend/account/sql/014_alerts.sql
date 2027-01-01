-- vega:brief-lock
-- 31 Dec 2026: the alerts a person asks Agon for (« préviens-moi quand un jeune explose en Ligue 2 »), what each found, and
-- where their e-mails go. All of it belongs to one account and goes with it (cascade). Failure modes:
-- backend/account/FAILURE_MODES.md, section 22.
SET LOCAL lock_timeout = '3s';

-- One row for an account that has an alert, erased with its last one. `sealed`: the address, readable by the functions that
-- hold the pass keys alone (src/alert-address.mjs): identity stays at Neon, and this base names nobody.
CREATE TABLE account.alert_targets (
  account_id text PRIMARY KEY REFERENCES account.accounts ON DELETE CASCADE,
  sealed text NOT NULL CHECK (char_length(sealed) BETWEEN 1 AND 800),
  lang text NOT NULL CHECK (lang IN ('fr', 'en', 'es', 'pt', 'de', 'nl', 'it', 'ru')),
  updated_at timestamptz NOT NULL DEFAULT now()
);

-- `title`: its name in the words of the conversation. `rule`: what is watched (src/alert-rules.mjs).
CREATE TABLE account.alerts (
  account_id text NOT NULL REFERENCES account.accounts ON DELETE CASCADE,
  alert_id uuid NOT NULL DEFAULT gen_random_uuid(),
  title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 120),
  rule jsonb NOT NULL CHECK (jsonb_typeof(rule) = 'object'),
  created_at timestamptz NOT NULL DEFAULT now(),
  checked_at timestamptz,
  PRIMARY KEY (account_id, alert_id)
);

-- What an alert found, once each. `mark`: a player's season or a player's match. `is_known`: already true when the alert was
-- made, so never sent. `mailed_at`: NULL while the e-mail is owed.
CREATE TABLE account.alert_finds (
  account_id text NOT NULL,
  alert_id uuid NOT NULL,
  mark text NOT NULL CHECK (char_length(mark) BETWEEN 1 AND 80),
  detail jsonb NOT NULL CHECK (jsonb_typeof(detail) = 'object'),
  is_known boolean NOT NULL DEFAULT false,
  found_at timestamptz NOT NULL DEFAULT now(),
  mailed_at timestamptz,
  PRIMARY KEY (account_id, alert_id, mark),
  FOREIGN KEY (account_id, alert_id) REFERENCES account.alerts ON DELETE CASCADE
);

GRANT SELECT, INSERT, UPDATE, DELETE ON account.alert_targets TO vega_account;
GRANT SELECT, INSERT, UPDATE, DELETE ON account.alerts TO vega_account;
GRANT SELECT, INSERT, UPDATE, DELETE ON account.alert_finds TO vega_account;
