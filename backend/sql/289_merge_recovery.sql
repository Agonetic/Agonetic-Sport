-- vega:brief-lock
-- Preserve proof of a counted result before deleting a copy. Redirects
-- without a proved result, including old redirects, authorise no rebuild.
SET LOCAL lock_timeout = '3s';

ALTER TABLE core.match_redirects ADD COLUMN retired_result jsonb;

-- A team and its matches move in the collector's transaction. The second
-- connection finishes grades, reviews and calculated rows after commit.
CREATE TABLE ops.club_merge_cleanup (
  retired integer PRIMARY KEY,
  survivor integer NOT NULL CHECK (retired <> survivor),
  fixtures jsonb NOT NULL,
  editions integer[] NOT NULL
);

-- Non-league sources can merge many teams in one committed batch.
CREATE TABLE ops.source_team_merges (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  team_ids integer[] NOT NULL CHECK (cardinality(team_ids) > 0),
  edition_ids integer[] NOT NULL,
  queued boolean NOT NULL DEFAULT false
);
