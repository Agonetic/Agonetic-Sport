# Failure modes: images off a phone's first screen, asked for before the page's code

27 December 2026. Code: `afterCode="phone"` in `dashboard/frontend/src/components/UI.jsx` (`Media`), its rule in `Media.module.css`; used by the
home's strip (`HomeMatchday.jsx`), the bottom of its two cards (`HomePlayers.jsx`) and a player's last matches (`PlayerScoutOverview.jsx`).
Tests: `tests/phone-later-images.test.mjs`, in the same order.

**Why.** A browser asks for a « lazy » image well before it is on screen (over 1,000 pixels away in Chrome, sideways too). On a phone, the home
and a player's page so asked for some fifteen crests nobody saw, about 100 KB, on the line their code was waiting on.

**The rule.** On a screen no wider than 480 px, these images have no box until the code runs, and a lazy image without a box is not asked
for. Then the class goes, and the browser decides as before. Wider, nothing changes.

| # | What could go wrong | What must happen |
|---|---|---|
| PI-1 | The image leaves the HTML, or a computer waits too | same HTML but for one class; the rule is a phone's |
| PI-2 | The code runs and the image stays hidden | the class goes with the first drawing of the browser |
| PI-3 | A crest of the strip that a phone shows waits | the match before the anchor, the anchor and the next one never do |

- **The code never comes** (line cut for good): these images stay blank on a phone. The page answers nothing then either.
- **No JavaScript**: the rule asks for `scripting: enabled`; the images come as before. So for a browser that does not know that word.
- **A phone on its side**: wider than 480 px, as before.
- **The same crest elsewhere on the page**: one use without the rule is enough for it to be asked for. Each use below the first screen has it.
- **Not covered**: images on the first screen (the players' list, the map of « S'il signe là »): they also come before the code, but are seen.
