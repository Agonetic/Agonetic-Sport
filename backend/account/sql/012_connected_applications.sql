-- vega:brief-lock
-- 31 Dec 2026: the applications (Claude, ChatGPT, Gemini) an account let in on the site, /autoriser. The MCP server takes the
-- token of these alone, so that removing one closes it at once: Neon Auth goes on renewing its tokens. Failure modes:
-- backend/account/FAILURE_MODES.md, section 20.
SET LOCAL lock_timeout = '3s';

-- `client_id`: the application's name at Neon Auth, a random one or the address of its own document.
-- `name`: what it calls itself; `host`: where the person was sent back, NULL for an application of their device.
CREATE TABLE account.mcp_apps (
  account_id text NOT NULL REFERENCES account.accounts ON DELETE CASCADE,
  client_id text NOT NULL CHECK (char_length(client_id) BETWEEN 1 AND 500),
  name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 80),
  host text CHECK (char_length(host) BETWEEN 1 AND 255),
  allowed_at timestamptz NOT NULL DEFAULT now(),
  last_used_on date,
  PRIMARY KEY (account_id, client_id)
);

GRANT SELECT, INSERT, UPDATE, DELETE ON account.mcp_apps TO vega_account;
