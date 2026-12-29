# Failure modes: the leader's figures leave and come back (AW)

Written on 26 December 2026. Tests: `tests/award-figures-stay.test.mjs`.

On `/classement-joueurs`, « Performances » (the chosen player's season: 22 matches, goals, xG, last five grades) appeared, gave way to « Chargement… » for 0.1 to 0.2 s, and came back. The page starts on the publication its HTML was made with and reads the player's season. The catalogue read beside it then names a newer publication, and the panel's name for that read holds the publication: another name, nothing to show, the same address asked again. Code: `useSeason` (`components/AwardPerformance.jsx`).

- **AW1. No answer yet.** « Chargement… », as before.
- **AW2. A new publication.** The player's figures stay until the new ones arrive, and if that read fails. The same address is still asked again: the browser answers it from what it has just received.
- **AW3. Another player, another season, another edition.** Never the figures of the one before: « Chargement… », or the failure and its button.
