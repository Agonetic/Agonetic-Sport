# Failure modes: the clubs and players a match names again are read together

27 December 2026. Tests: `backend/tests/test_store.py` (the numbers in their docstrings).

The details of one match name the same 40 to 50 clubs and players, in eight files. For each of them, in each file, `Store.entity()` sent about five statements, one after the other, to find that nothing had changed: its lock, its picture, its key, its row, its key once more. One finished match took 1,841 statements.

**The rule.** `Store.references()` locks the same keys and the same rows, in the same order. Then it reads what the base holds for all of them at once. A reference that says nothing new needs nothing else. Every other one goes through `entity()`, unchanged.

| # | What could go wrong | What must happen |
|---|---|---|
| KR1 | A match has more players | the number of statements does not follow; no row is written again |
| KR2 | A name, a number, a country or a picture differs from the base | `entity()` writes it, as before |
| KR3 | The player, club, coach or ground is new | `entity()` creates it, as before |
| KR4 | The key was retired | it only resolves; the live row keeps its values |
| KR5 | The row was merged into another | the reference leads to the row that stays; nothing is written |
| KR6 | Opta holds the entity too | Opta's values stay, an empty one is filled, PitchAPI's spelling is kept as evidence |
| KR7 | PitchAPI gives a new spelling, or a blank name | the spelling is recorded once; a blank name erases nothing |
| KR8 | A picture's address is not in the base yet | `entity()` adds it, as before |
| KR9 | A country is not in the base yet, even for an entity whose values are Opta's | `entity()` adds it, as before |
| KR10 | A repair merges an entity while the match waits for its row | the read comes after the locks, so it sees the repair |
| KR11 | A repair moves a key to another row meanwhile | that row was not locked: the reference goes through `entity()` |

What stays as it was: the references of `save_references()` rows (the league catalogue), which call `entity()` one by one; they come once a week for each league.

One thing differs, and nothing reads it: a repeated `INSERT ... ON CONFLICT DO NOTHING` on `core.assets` used up a picture number each time. It no longer does.

## Compared at random

The former path and this one received the same random references, one base each: names, numbers, pictures and countries that are new, missing, blank or unchanged, several files in one transaction, and between them merges, retired keys, new Opta links and edits by hand. After each of 960 batches, every row, every rewritten row, every queued task and what the transaction remembers were the same. Six deliberate errors were all seen.

Six sessions at once, two of the former path and four of this one, named the same 30 players for 30 seconds: 2,222 batches, no deadlock, and each player ended with what the last batch had said.
