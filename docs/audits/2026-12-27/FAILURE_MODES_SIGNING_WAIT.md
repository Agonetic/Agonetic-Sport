# Failure modes: « S'il signe là » opens without reading the value of every player

Written with the code (27 December 2026). Tests: `backend/api/test/signing.test.mjs`, `backend/tests/test_signing.py`. The page and its calculation: `docs/FAILURE_MODES_SIGNING.md`.

The page opens on the dearest player outside the five leagues, and names eight others. To find them, each request read the last value of every player outside these leagues (thousands), a page of the disk at a
time, with every name and picture: 8,089 pages on a base of 9,000 such players, 4.1 s on the site when nothing is in memory. The same for a player asked for, whose answer names the eight too. The past transfers were
named the same way, all of them, to show eight or seven.

**The rule.** The worker keeps the 40 dearest when it writes the day, beside the model, in the row the API reads already (`payload.ideas` of `agg.signing_models`: the day and the players, `signing.dearest`). The API looks for its nine clubs among them, at their present values. The past arrivals are chosen without their names and pictures, then named. No migration.

- **SW1.** Nothing kept (until the first night after the Deploy, a base just made), or fewer than nine clubs among them (a player merged since, 40 dearest in a few clubs): all the players are read, as before.
- **SW2.** Nine clubs among the 40 are the nine dearest of all: the 40 are the first in the very order the API shows (the value, the club's Elo, the number), and a club has one Elo.
- **SW3.** A value read after the day was written: it counts at once for the 40, whose order is the present one. A player who was not among them enters at the next night's calculation, where he entered at once.
- **SW4.** A value through a link in quarantine, or a merged player: ignored, as `api.signing_players` does.
- **SW5.** A worker of the previous Deploy writes the next day without them: their day is no longer the one in place, all the players are read. An API of the previous Deploy ignores them.
- **SW6.** A new model takes the place of the last after the day was written: it keeps the day's players.

## Not covered

- Until the first night after the Deploy, the example is as slow as before; the past transfers are not.
