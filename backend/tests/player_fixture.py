"""Player identities and appearances shared by the two duplicate-player suites."""


class PlayerFixture:
    def player(self, name, provider, born=None):
        found = self.one("INSERT INTO core.players(name, birth_date) VALUES (%s, %s) RETURNING id", name, born)
        self.key("player", provider, found)
        return found

    def plays(self, match, player, shirt, club=None, minutes=90, *, season=None):
        if season is None:
            season = self.one("SELECT season_id FROM core.matches WHERE id = %s", match)
        self.x("INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter, shirt_number) VALUES (%s, %s, %s, %s, true, %s)", season, match, club or self.home, player, shirt)
        self.x("INSERT INTO core.player_match_stats(season_id, match_id, team_id, player_id, minutes_played, goals, touches) VALUES (%s, %s, %s, %s, %s, 1, 40)", season, match, club or self.home, player, minutes)
