# One art direction

Read this before you draw or change anything a person sees: a page, a chart, an e-mail, an image to share, an answer of the assistant, a PDF, a page of agonetic.com. The owner asked for it on 1 January 2027: when a chart has one style here and another style there, the whole product looks amateur.

**The rule: colour says who we are talking about. Everything else is ink or grey.**

Three consequences:

1. **Reuse before you draw.** Look for the chart, the block or the e-mail that already does the job, and use its component. A new style for the same thing is a defect, even a pretty one.
2. **The screen next door is not proof.** Many charts are older than this page and do not follow it yet (last section). Copy this page, not them.
3. **A need this page does not cover** changes this page first, with the owner's choice on an image, in the same pull request. Never a local exception.

## Charts

| What | Rule |
| --- | --- |
| Ground | The page itself. No card, tint or frame of the chart's own, no gradient under a line. |
| Two teams | Their crests' colours: `--chart-home` and `--chart-away`, set by `useCrestColours`. |
| One player or club | The colour of its club's crest: `--club`, set by `useCrestColours` called with one club. What it is compared with (opponent, past matches, average, second measure) is `--chart-other`; the crowd behind it is `--chart-rest`. |
| Two players | The colours of their two clubs, as for two teams. |
| Nobody in particular | A ranking of many, a market, a model, a nation: ink, `--ink-strong`, which is also what `--club` gives when nobody sets it. The line being read may be ink and the others grey. |
| Better or worse | One green, `--win`, and one red, `--danger`, only for a gap with a sign, or a result (won, lost). Never for a series, a grade or a title. |
| A grade | A pill without colour: a high one is filled with ink, an ordinary one is quiet, a low one has muted figures. |
| A level among players | The one scale in five steps, `--mq-pos-2` to `--mq-neg-2`. It is used for nothing else. |
| Figures | Ink. A figure takes a colour only as the key of its own series, or for a gap with a sign. |
| Real or expected | Filled: it happened (a goal). Hollow: expected, or a shot without a goal. |
| Pitch | Thin lines (`--pitch-line`) on the page's ground (`--pitch`). No green, no blue, no mown stripes. The same pitch everywhere. |
| Bars | 8 px thick, straight at zero, 3 px round at the end of the value only, no track behind. Columns: 18 px at most, unless there are fewer than ten. |
| Lines | 2 px, straight between two points. A dot only where there is a value. |
| Grid | Thin horizontal lines in `--grid`, the zero a little stronger. No vertical lines, no frame. |
| Text | Inter, figures of equal width. Axes 11 px in `--muted`, values 12 px. Drawn at the real width of the screen: a stretched drawing changes the size of its text. |
| Key | Above the chart, same marks as in it. None when the name can stand next to the mark. |
| Touch and hover | The two bubbles that exist, and no third: `SeasonTip` for the many small marks of a chart, `HoverCard` for a card of figures. What they say can be reached by keyboard and by touch. |

Start from the parts that exist: `components/analysis-kit.jsx` (block, chart, key, scale, ticks) and `services/crest-colours.js`. A crest whose first colour cannot be read on the ground gives its next one.

## Everything else

- **Colours.** The tokens of `brand-tokens.css` and `theme.css`, in light and in dark. Night `#121417`, ink `#121517`, paper `#f2f1ed`. A colour written by hand in a file is refused by `tests/design-charter.test.mjs`. Where tokens cannot go (an e-mail, an image), take the values already written in `dashboard/shared/mail-page.js` and `mail-poster.js`.
- **Type.** Inter for data, buttons and legal pages. EB Garamond for the title of something written or personal: a dossier of Agon, the account, sign-in, an alert. Sizes come from `--text-*`.
- **Shapes.** No frame, card, rounded corner or icon that carries nothing. Thin rules and white space separate things.
- **Buttons.** Pills on the site. In an e-mail, one button with straight corners.
- **Fields.** Plain ground, no border, in every state.
- **Loading.** Only the loaders of Dot Matrix, through `DotLoader`.
- **Movement.** Nothing moves by itself on a phone.
- **Logo.** The files and margins of `docs/brand/README.md`.

## The same hand on each surface

| Surface | What holds it | Accepted model |
| --- | --- | --- |
| The platform | tokens, `analysis-kit.jsx`, pills | the match page |
| E-mails | `mail-page.js` | the sign-up code |
| Alerts and shared images | `mail-poster.js`, `server/alert-poster.js` | the alert drawn in dots |
| Agon and the plugins | the same tokens and the chart rules above | the match dossier |
| agonetic.com | its own stylesheet, with the same paper, ink and EB Garamond | its legal pages |

A chart keeps its colours when it changes surface: a player who is red on the site is red in the e-mail and in the answer of Agon.

## Before you show it

Answer each with yes or no, on the real result, light and dark, on a phone and a computer.

- Beside the accepted model of the same surface, does it look made by the same hand?
- Can you say, for each colour on the screen, who it stands for?
- In grey, does the chart still read?
- Does the same player, team or measure have the same colour everywhere it appears?
- Did you add no colour, radius, text size, pitch or bubble of your own?

## Not there yet

What still has another style, to redraw with the owner's approval: the two-pixel bars of a match's statistics, the track left behind some bars out of a hundred (player list, percentiles, squad), the pages of a nation. Delete a name from this line once it follows the rule.
