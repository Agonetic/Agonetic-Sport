-- vega:online
-- 31 Dec 2026: the match dossiers Agon writes, kept so that the link of one can be shared. A dossier belongs to nobody:
-- it holds a match's public figures and the words written from them, never who asked nor what they typed. Failure modes:
-- backend/account/FAILURE_MODES.md, section 21.
SET LOCAL lock_timeout = '3s';

-- `dossier_id`: the link itself, drawn at random. `made_from`: what it was written from, hashed, so that the same match
-- asked again the same day is read instead of written. `content`: what the page draws (backend/assistant/src/dossier).
CREATE TABLE account.match_dossiers (
  dossier_id uuid PRIMARY KEY,
  match_id text NOT NULL CHECK (match_id ~ '^m_[A-Za-z0-9]{6,8}$'),
  lang text NOT NULL CHECK (lang IN ('fr', 'en', 'es', 'pt', 'de', 'nl', 'it', 'ru')),
  made_from text NOT NULL CHECK (made_from ~ '^[a-f0-9]{64}$'),
  made_at timestamptz NOT NULL DEFAULT now(),
  content jsonb NOT NULL CHECK (jsonb_typeof(content) = 'object')
);
CREATE INDEX match_dossiers_same ON account.match_dossiers (match_id, lang, made_from, made_at DESC);

GRANT SELECT, INSERT ON account.match_dossiers TO vega_account;
