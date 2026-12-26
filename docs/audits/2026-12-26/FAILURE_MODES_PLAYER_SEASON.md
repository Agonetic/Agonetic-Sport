# Failure modes: a player's season asked before it is drawn

Written on 26 December 2026. Tests: `tests/player-season-ahead.test.mjs` (the numbers in the names).

On a player's page, another season was asked only once the page had redrawn. The first choice also reads the manifest's details, which the page's HTML leaves out; they nearly always carry a newer publication, and every read is named by it: the season under way was dropped and asked again. It is now asked at the tap, the season before the one shown when the menu opens, and the page keeps its publication while the details come.

| # | What could go wrong | What must happen |
|---|---|---|
| PS1 | The last season of the list, or one the catalogue does not know, has none before it | nothing is asked ahead |
| PS2 | The read ahead has another name than the page's: it is asked twice | one name, one read: the page finds the answer or joins the read |
| PS3 | The season shown is tapped again; the player or the season is unknown; the API has no short read | nothing is asked ahead: the page as before |
| PS4 | The read ahead fails | nothing is kept or said; the page asks again, and shows today's message if that fails too |
| PS5 | The page would stay on an old publication | only for the read of the missing details; the regular check, four minutes at most after the page was made, takes the new one. A read refused for its old publication (409) has the manifest read again, as today |
| PS6 | The menu is opened for nothing | two reads more, 59 KB compressed: his season before (15 KB) and, where the tab compares him, the clubs' levels of that season (45 KB, the same for every player, kept 5 minutes at the edge). Not twice in five minutes. A first choice of another season makes 8 reads where it made 12, these two included |
| PS7 | A read is refused for its old publication, or the regular check comes, while the details are on their way: all share one request, and its answer was given the old publication. The page stayed on it for four minutes more | whoever else asks for the manifest ends the hold: the answer is taken as it came (`manifestReads`) |
| PS8 | The reader saves data (`saveData`), or the line is 2G | no guess when the menu opens, as for the links; the season tapped is still asked at the tap |
| PS9 | The hold reaches further than the player's page: every page that lacks a detail of the manifest has it (a club's older season, a competition opened from the home page) | the same final text as before, fewer reads: 19 to 11 for a club's older season, 8 to 6 for a competition's |
