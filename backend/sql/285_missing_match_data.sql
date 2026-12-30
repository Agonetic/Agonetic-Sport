-- vega:brief-lock
-- What a finished match is still missing, family by family, and when it is asked for again (docs/FAILURE_MODES_MISSING_DATA.md).
-- The reference locks core.matches for the time of this file: the rows of the past come with 286.
SET LOCAL lock_timeout = '3s';

CREATE TABLE ops.missing_match_data (
  match_id integer NOT NULL REFERENCES core.matches(id) ON DELETE CASCADE,
  family ops.fetch_family NOT NULL,
  reason text NOT NULL CHECK (reason IN ('unavailable', 'empty', 'error')),
  requests smallint NOT NULL,
  first_missing_at timestamptz NOT NULL DEFAULT now(),
  last_request_at timestamptz NOT NULL DEFAULT now(),
  next_request_at timestamptz,
  PRIMARY KEY (match_id, family)
);
COMMENT ON COLUMN ops.missing_match_data.next_request_at IS 'Empty: not asked again.';
CREATE INDEX missing_match_data_due ON ops.missing_match_data (next_request_at) WHERE next_request_at IS NOT NULL;
