---
name: football-data
description: Answer football (soccer) questions with Agonetic Sport's data. Use for a player's season, a club or national team, fixtures and results, standings, player rankings on a statistic, or where a season is heading.
---

# Football data from Agonetic Sport

The Agonetic Sport server has read-only tools. Their names and their answers are in French; answer in the person's own language.

| The question | The tool |
| --- | --- |
| Which players or clubs share this name? | `rechercher`, one name at a time |
| A player's season and last matches | `fiche_joueur` |
| A club's season | `fiche_club` |
| A national team | `fiche_selection` |
| One match, played or to come | `match` |
| Fixtures and results | `calendrier` |
| The official table of a competition | `classement` |
| Agonetic's own rankings of players, clubs and national teams | `classement_agonetic` |
| The best players on a statistic | `meilleurs_joueurs` |
| The chances of a match to come | `prevision_match` |
| How a season may end | `prevision_saison` |
| The Ballon d'Or race as Agonetic computes it | `ballon_or` |
| A player to find on several criteria, or to replace another | `chercher_joueurs` |
| Players who resemble another | `joueurs_ressemblants` |
| Two to six players side by side | `comparer_joueurs` |
| Why a club concedes, scores or wins more or less than the others | `analyser_club` |
| What if a club wins or loses its next matches? | `simuler_saison` |
| What if a player moved to another club, or was missing? | `simuler_transfert` |

## Working through a question

1. Give the tools the full name of the player or club (`Kylian Mbappé`, `Marseille`). When several share it, the tool lists them: call again with the identifier of the right one, or ask the person which one they mean.
2. Ask for the one thing the question needs. To compare players, one call to `comparer_joueurs`; when the account does not open it, read each one once.
3. Give the figures as the tools give them, with the season they belong to. Each answer carries its page on the website (`page`), which is its source.

## What the answers do not say

- A field that is missing is not a zero. Say that Agonetic does not have it.
- `reserve` or "hors de l'offre de ce compte" means that this account does not open the figure. Say so, and do not estimate it.
- Projections and match chances are a model's estimates. Present them as such. They are not betting advice, and there are no odds here. A « what if » gives the season before and after: say what was assumed, and that it is an estimate.
