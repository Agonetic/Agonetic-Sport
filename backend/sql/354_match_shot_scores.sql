-- vega:online
-- A late calculation must never lend its probability to a different attempt.
-- As in 319, the provider's own fields remain visible while rescoring.
SET LOCAL lock_timeout = '3s';

CREATE OR REPLACE VIEW api.match_shot_rows AS
SELECT s.season_id, s.match_id, s.shot_no, s.provider_shot_key AS id, s.period::text AS period, s.minute, s.minute_added,
  api.public_id('team', s.team_id) AS team_id,
  api.public_id('player', s.player_id) AS player_id,
  CASE WHEN s.player_id IS NULL THEN s.reported_player_name ELSE p.name END AS player_name, pa.source_url AS player_image_url,
  api.public_id('player', s.keeper_id) AS keeper_id, k.name AS keeper_name, ka.source_url AS keeper_image_url,
  s.x, s.y, s.xg, s.xgot, s.is_on_target, s.goal_crossed_y, s.goal_crossed_z, s.is_inside_box,
  s.outcome::text AS outcome, s.situation::text AS situation, s.body_part::text AS body_part,
  s.is_blocked, s.blocked_x, s.blocked_y, s.is_own_goal, s.is_saved_off_line, v.xg AS vega_xg,
  st.curve_label,
  st.vertical_label,
  st.technique AS shot_technique,
  st.is_deflected,
  st.swerve_signed_m::numeric::float8 AS swerve_signed_m,
  st.agonetic_xgot::numeric::float8 AS agonetic_xgot
FROM core.shots s
LEFT JOIN agg.shot_xg v ON v.season_id = s.season_id AND v.match_id = s.match_id AND v.shot_no = s.shot_no
  AND s.period IS DISTINCT FROM 'penalties' AND v.shot_version IS NOT DISTINCT FROM s.shot_version
LEFT JOIN core.players p ON p.id = s.player_id LEFT JOIN core.assets pa ON pa.id = p.photo_asset_id
LEFT JOIN core.players k ON k.id = s.keeper_id LEFT JOIN core.assets ka ON ka.id = k.photo_asset_id
LEFT JOIN agg.shot_trajectories st
  ON st.season_id = s.season_id AND st.match_id = s.match_id AND st.shot_no = s.shot_no;
