# Failure modes: a comparison reads the players it counts

27 December 2026. Tests: `tests/comparison-peers.test.mjs`, in the same order.

« Comparer » places each player among those of his role who played enough (270 minutes for a duel, 450 for three or four players). It read every player of his competitions, all roles and one minute included: 2,479 for the Champions League and Ligue 1, 3.7 MB, 4.1 s in production when nothing holds the answer. A forward was counted with 249 of them.

**The rule.** Each player's own matches, which the duel shows anyway, are read first: they give his role and his minutes. The others are then asked by role and by minutes (`group`, `minTotalMinutes`), which the API already knows. When his own row does not come back under that role, everyone is read, as before.

| # | What could go wrong | What must happen |
|---|---|---|
| CP-1 | Two roles, or two sets of competitions | one narrow read each; the same places, medians and counts as when everyone was read |
| CP-2 | Two players of one role in the same competitions | one read, so the peers' cloud is still drawn as one |
| CP-3 | One of them has not played enough | his figures are not in the narrow read: their role is read whole, once for both |
| CP-4 | The API judges his role otherwise than his matches | everyone is read |
| CP-5 | His own matches cannot be read | everyone is read; the match-by-match blocks say their failure, as before |
| CP-6 | An API without `group` or `minTotalMinutes` | the lines that hold the role, or no floor of minutes |
| CP-7 | The names of the competitions | in one order (alphabetical) whoever is read: they are shown only when the two players' differ |
| CP-8 | The reader asks for fewer minutes than the comparison opened on | the role is read whole at that moment; for more, nothing is read |

The three or four players of the wider comparison now have their own matches read too, 50 to 70 KB each before compression.
