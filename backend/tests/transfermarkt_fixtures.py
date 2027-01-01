"""The Ligue 1 season shared by the absences and writer replays."""


def seed_ligue_1(db, *, competition_key=None, with_lineups=False):
    """Two clubs and four players, optionally with squad memberships and starting lineups."""
    x = db.execute
    x("INSERT INTO core.seasons(id, label) VALUES (2025, '2025/2026'), (2026, '2026/2027') ON CONFLICT DO NOTHING")
    x("SELECT core.ensure_season_partitions(2025)")
    x("SELECT core.ensure_season_partitions(2026)")
    x("INSERT INTO core.competitions(id, name, country_code, kind) VALUES (30, 'Ligue 1', 'FRA', 'league')")
    if competition_key:
        x("INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id) VALUES ('competition', 'pitchapi', %s, 30)",
          (competition_key,))
    x("INSERT INTO core.competition_seasons(id, competition_id, season_id, native_label, is_current) VALUES (30, 30, 2026, '2026/2027', true)")
    x("INSERT INTO core.teams(id, name, country_code) VALUES (1, 'Paris Saint-Germain', 'FRA'), (2, 'Olympique Lyonnais', 'FRA')")
    x("""INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id)
         VALUES ('team', 'pitchapi', 't_psg001', 1), ('team', 'pitchapi', 't_ol0002', 2)""")
    if with_lineups:
        x("INSERT INTO core.team_seasons(team_id, competition_season_id) VALUES (1, 30), (2, 30)")
    x("""INSERT INTO core.players(id, name, short_name, birth_date) VALUES (10, 'Kylian Mbappé', 'K. Mbappé', NULL),
           (11, 'Ousmane Dembélé', 'O. Dembélé', NULL), (12, 'Achraf Hakimi', 'A. Hakimi', NULL), (13, 'Vitinha Ferreira', 'Vitinha', NULL)""")
    x("""INSERT INTO core.matches(id, competition_season_id, season_id, source, status, home_team_id, away_team_id, kickoff_at, match_date)
         VALUES (500, 30, 2026, 'pitchapi', 'finished', 1, 2, '2026-09-01T19:00:00Z', '2026-09-01'),
                (501, 30, 2026, 'pitchapi', 'finished', 2, 1, '2026-10-01T19:00:00Z', '2026-10-01')""")
    for match in (500, 501):
        for p in (10, 11, 12, 13):
            x("INSERT INTO core.player_match_stats(season_id, match_id, team_id, player_id, minutes_played) VALUES (2026, %s, 1, %s, 90)", (match, p))
            if with_lineups:
                x("INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter) VALUES (2026, %s, 1, %s, true)", (match, p))
    # The ids above are given: the writers' own rows take theirs after them.
    for table in ("teams", "players", "matches", "competitions", "competition_seasons"):
        x(f"SELECT setval(pg_get_serial_sequence('core.{table}', 'id'), 1000)")
