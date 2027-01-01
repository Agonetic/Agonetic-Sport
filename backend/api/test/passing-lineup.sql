-- The third passing partner belongs to the home side. Only these two suites
-- need the extra starter. Player 104 keeps his shots for the visitors.
INSERT INTO core.players(id,name) VALUES (105,'Lou Martin');
INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES ('player','pitchapi','p_aaaab5',105);
INSERT INTO core.lineup_players(season_id,match_id,team_id,player_id,is_starter,position_id)
VALUES (2025,1,1,105,true,61);
INSERT INTO core.pass_network_edges(season_id,match_id,team_id,from_player_id,to_player_id,passes)
VALUES (2025,1,1,101,105,2), (2025,1,1,102,105,9);
