-- vega:online
-- 286 only wrote down the analytics refused more than a day after the kick-off. On 29 December 2026 the source had them for 7
-- of those matches (3. Liga, 7 and 8 November): each of these rows is due once too (docs/FAILURE_MODES_MISSING_DATA.md, D12).
UPDATE ops.missing_match_data SET next_request_at = now()
WHERE next_request_at IS NULL AND requests = 1 AND reason = 'unavailable'
  AND family IN ('advanced', 'advanced_players', 'network', 'heatmaps');
