-- vega:brief-lock
-- 31 Dec 2026: the assistant's conversations, kept for their account so that a person finds one again and goes on with it.
-- Each belongs to one account, is deleted by it, and goes with it (cascade). Failure modes:
-- backend/account/FAILURE_MODES.md, section 19.
SET LOCAL lock_timeout = '3s';

-- `conversation_id` is the page's own choice: it names nothing outside its account.
-- `bytes`: what its turns hold, to keep an account's whole within a bound (src/conversation-store.mjs).
CREATE TABLE account.assistant_conversations (
  account_id text NOT NULL REFERENCES account.accounts ON DELETE CASCADE,
  conversation_id uuid NOT NULL,
  title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 120),
  bytes integer NOT NULL DEFAULT 0 CHECK (bytes >= 0),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (account_id, conversation_id)
);

-- One question and its answer. `turn_id`: the question's receipt (008), so that the same turn sent twice is kept once.
-- `steps`: the reads it was drawn from; `charts`: the lines drawn above it, both as the page received them.
CREATE TABLE account.assistant_turns (
  account_id text NOT NULL,
  conversation_id uuid NOT NULL,
  turn_id uuid NOT NULL,
  asked_at timestamptz NOT NULL DEFAULT now(),
  question text NOT NULL CHECK (char_length(question) BETWEEN 1 AND 4000),
  answer text NOT NULL CHECK (char_length(answer) BETWEEN 1 AND 60000),
  stop text NOT NULL CHECK (stop IN ('end', 'length', 'stopped')),
  steps jsonb NOT NULL CHECK (jsonb_typeof(steps) = 'array'),
  charts jsonb NOT NULL CHECK (jsonb_typeof(charts) = 'array'),
  PRIMARY KEY (account_id, conversation_id, turn_id),
  FOREIGN KEY (account_id, conversation_id) REFERENCES account.assistant_conversations ON DELETE CASCADE
);

GRANT SELECT, INSERT, UPDATE, DELETE ON account.assistant_conversations TO vega_account;
GRANT SELECT, INSERT, DELETE ON account.assistant_turns TO vega_account;
