-- vega:online
-- One shared balance per UTC billing month. NULL means the previous reader
-- already ran in this month and its exact spend needs confirming.
SET LOCAL lock_timeout = '3s';

CREATE TABLE ops.odds_credits (
  month date PRIMARY KEY CHECK (extract(day FROM month) = 1),
  spent smallint CHECK (spent BETWEEN 0 AND 500)
);
REVOKE ALL ON ops.odds_credits FROM vega_collect;
GRANT SELECT, INSERT, UPDATE (spent) ON ops.odds_credits TO vega_collect;
