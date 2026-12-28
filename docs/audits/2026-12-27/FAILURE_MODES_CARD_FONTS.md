# Failure modes: the fonts of the share images and of a report's images

27 December 2026. Tests: `tests/card-fonts.test.mjs` (CF-1 to CF-4).

The two routes that draw images (`/api/og`, `/api/rapport/image`) read six font files: Latin, rare Latin letters and Cyrillic, regular and bold. All six had the name « Inter ». The drawing (Satori, in `next/og`) takes one file for a name and a weight, the first, so four of the six were read and never used. A letter missing from the first file (the « ć » of Vušković, all of Russian, the tick of a match's result) was then asked of Google Fonts, up to three calls one after the other, without a limit of time, and came back in another font, never bold. A process kept what it had been given; each new one asked again. 6 % of 6,786 players' names and 7 % of 1,722 clubs' have such a letter.

**The rule.** Each file has a family of its own; the drawing looks in the other families for a letter the first lacks. A sign that no file has is drawn as a shape.

| # | What could go wrong | What must happen |
|---|---|---|
| CF-1 | A name with a rare letter, a Russian card | no call outside |
| CF-2 | The tick beside the result of a match (`report-cards.jsx`) | drawn as a path, no call outside |
| CF-3 | A text added in one of the eight languages has a letter no file holds | the test names the call it makes |
| CF-4 | A rare letter in a bold name | drawn, and bold |
| CF-5 | Google Fonts does not answer | nothing waits for it: before, the image never came |
| CF-6 | A name in a script no file holds (one club of 1,722: Công An Hà Nội) | as before: asked of Google Fonts, without a limit |
| CF-7 | A card whose letters are all in the first file | the same bytes as before |
