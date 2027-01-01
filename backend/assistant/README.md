# The assistant and the MCP server

Two doors on the same reading tools (`src/tools`):

- **the assistant** answers a question in the site. Our key, our model, our cost: Plus and above;
- **the MCP server** gives the tools to the AI the reader already uses (Claude, ChatGPT, Google's applications: `plugins/`).
  No model on our side: every account, and each read gives what its plan opens.

Each is a Lambda of its own (`infra/aws/account-ai.yaml`), beside the site and the account API: if one stops, nothing
else does. Neither holds a database connection nor a payment key. A tool reads the public API through CloudFront with a
pass signed at the reader's level, so the gate that refuses a reserved read to a browser refuses it here too.

| Folder | What it holds |
|---|---|
| `src/tools` | The tools both doors share, the alerts, which only the assistant has (`alerts.mjs`), the API client, the names people use turned into identifiers |
| `src/agent` | The model loop, the prompt, the HTTP handler of the assistant, the tools it alone has (`OWN_TOOLS`, `tools.mjs`) |
| `src/dossier` | The match dossier: its figures, its words, the tool that makes it (Agon's alone) |
| `src/mcp` | The MCP handler, its key and token checks, the questions ready to pick (`prompts.mjs`), the charts (`charts.mjs`) |
| `lambda` | The two entries |
| `eval` | The questions and their checks, to choose a model or judge a change on facts |

The quotas are `dashboard/shared/assistant-plans.js`; the store that counts them is `backend/account/src/assistant-store.mjs`.
The assistant's is a week, from Monday (UTC), counted in what the model costs us (`src/agent/cost.mjs`), not in questions: a
long conversation uses more of it than a short question. The reader sees the share used and the day it starts again.
What can go wrong: `FAILURE_MODES.md`. How to open either: `DEPLOYMENT.md`.

## The assistant's request

`POST /assistant/ask`, header `X-Vega-Session` (the Neon session's JWT, added by the site's relay `/api/assistant`, never
seen by the browser), and `X-Vega-Zone`, the reader's time zone as their browser names it (« Europe/Paris »), in which the
hours of the matches are then given; JSON body:

```json
{ "question": "Qui marque le plus en Ligue 1 ?", "history": [{ "question": "…", "answer": "…" }], "lang": "fr", "conversation": "4350855c-dced-47a2-8980-99a5edb7e499" }
```

`question`: 1,000 characters at most. `history`: the last turns as text, oldest first, 6 at most, as the browser holds them;
each text is read up to 4,000 characters. `lang`: one of the site's eight. `conversation`: the name, a UUID, that the page
gave to this conversation; without it nothing is kept.

What is answered is then kept in the account (`backend/account/src/conversation-store.mjs`): the question, the answer, the
reads with what they found and the charts, as they were shown, a stopped answer up to where it stopped. A failure or a refusal is not. The
page lists, opens and deletes through the account API (`/account/conversations`).

Refused before anything is spent: a JSON `{ "ok": false, "error": { "code", "message", "retry", … } }`, as the account API
gives. `QUOTA_REACHED` (429) adds `scope` (`week`), `level` and `resetsOn` (the Monday it opens again).

Accepted: `200 text/event-stream`, one JSON object per event:

| Event | Data | Meaning |
|---|---|---|
| `step` | `{ "id", "tool", "subject", "measure"? }` | A tool is being read; `subject`: the person, club, match or competition it is about, by name, or null; `measure`: the statistic ranked, under the read's own key |
| `read` | `{ "id", "ok", "found"? }` | That step has ended; `found`: the first names it gave, `{ "name", "page" }`, four at most; `ok: false`: it gave nothing |
| `text` | `{ "text" }` | A piece of the answer, in Markdown (paragraphs, lists, bold, tables, links to `/…` pages) |
| `chart` | `{ "scope", "measures", "rows", … }` | The lines of a read, to draw above the answer (`src/tools/chart.mjs`): two at most, never taken back by `reset` |
| `reset` | `{}` | Forget the text received so far: the answer starts again |
| `next` | `{ "questions" }` | Two or three questions to go on with, at the end of a whole answer; not kept in the conversation |
| `done` | `{ "used", "resetsOn", "stop", "kept" }` | The end. `kept`: whether it is in its conversation (absent when none was named). `used`: the share of the week used, 0 to 100; at 100 no question is taken. `stop`: `end`, `length` (cut short), `refused` (declined: no text; `refunded` is then there too) |
| `error` | `{ "code", "message", "retry", "used", "resetsOn", "refunded" }` | The end, without an answer. `refunded`: whether the question was given back (`REFUNDS_PER_DAY`) |

The names of players, clubs, matches and competitions that the tools gave come out as links to their pages, whether the model
linked them or not (`src/agent/names.mjs`). The reader's favourites, which the account store hands over with the question,
are told to the model as data, so « mon équipe » is answered at once.

A comment line (`: …`) keeps the connection open. Nothing after `done` or `error`.

The codes of `error`: `ASSISTANT_BUSY`, `ASSISTANT_TIMEOUT`, `ASSISTANT_NO_ANSWER` (`retry: true`), `ASSISTANT_UNAVAILABLE`
(our key or our request: `retry: false`), `INTERNAL`. A question lasts 140 seconds at most, and twelve reads.

## A match dossier

`GET /assistant/dossiers/<id>`, no session: `{ "ok": true, "data": { "id", "match", "lang", "madeAt", "content" } }`, or `404 DOSSIER_GONE`.
`content` is what the site's page `/dossiers/<id>` draws (`src/dossier/facts.mjs`) with its `words`. It never changes. The tool
`dossier_match` writes it when a reader asks Agon to prepare a match, and the answer holds its link.

Three asked to the real model on 31 December 2026: $0.045 to $0.050 each, 15 to 20 s, about five questions' worth. A week holds
four of them in Plus and fourteen in Pro, if nothing else is asked. Two of the three had been written twice whole; since then,
only the texts refused are (`eval/dossiers.mjs` measures it, and names what was refused). Two written by Agon on the beta:
$0.033 and $0.049, 15 and 17 s, the whole question included.

## On this computer

`node src/agent/local.mjs --fake` answers the same request on `http://127.0.0.1:8791/assistant/ask`, with the real tools on
the read API of `VEGA_READ_ORIGIN` (`http://127.0.0.1:8765`) and a scripted model: best scorers, a table, the Ballon d'Or, one
or two names, a bet. Any `X-Vega-Session` is one account of `LOCAL_LEVEL` (2). Without `--fake`, `VEGA_ANTHROPIC_API_KEY` pays.

## Choosing the model

`eval/run.mjs` puts sixty-two questions, traps and charts among them, to the latest Opus, Sonnet and Haiku: what passes, the cost, the
wait. It says its price first and asks for `--yes`. The facts are read from Agonetic at that moment, by the same tools.

The pass rate covers judged answers. A missing reference contributes to the separate unjudged count.
Player totals must agree with the named player's statistic. Result lists require each team's score.
These checks are conservative about unusual phrasing and tables, so read the saved answers as well.

**31 December 2026**, Sonnet 5.6 alone, before and after the tools took names, as a free account (what a plan opens is not judged), three
questions at once on each side. Each of the 62 answers after was read against its own reads: no wrong figure, player or club.

| | Before | After |
|---|---:|---:|
| Passed | 51 of 58 | 53 of 58 |
| 1,000 questions | $9.44 | $8.36 |
| Turns with the model, mean | 2.5 | 2.0 |
| Whole answer, median | 20.4 s | 18.6 s |

The waits of that table are not a reader's. On the beta the same day, a question with one read took 3 to 5 s whole, a comparison 15 to
19 s (five answers). `--at-once 1` measures one reader alone, and the report counts the requests refused for the key's rate.

Asked again that evening one at a time, the same 62: one false answer (four scorers with 6 goals, when they are six: the list was
cut among equals, A21) and four awkward ones, corrected since and not asked again. First word or chart at 3.7 s (median), whole
answer 3.8 s, the slowest tenth 5.9 s; $8.60 for 1,000. No request was refused for the key's rate: 18 s was the wait of three
questions at once, for a reason not established.

The figures below are older. The evaluation on 25 December 2026 included a human review, used effort
`low` and ran three questions at once. The previous automated grader credited some missing references and
unrelated numbers. These answers have not been rescored with the current checks.

| | Opus 5.6 | Sonnet 5.6 | Haiku 5.5 |
|---|---|---|---|
| Passed, second series | 49 of 50 | 48 of 50 | 26 of 29, then the connection dropped |
| Wrong facts of the model's own, two series | none | none | two |
| 1,000 questions | $17.58 | $9.17 | about $0.50 |
| Whole answer, median | 13.5 s | 14.4 s | 9.0 s |

What Opus and Sonnet missed is no wrong answer: a question asked back without a search, two links taken off. Two of Sonnet's
answers in the first series, and none in the second, ran into the 90 seconds. Our own reads are 0.7 s of the wait.
The draft selected Sonnet 5.6 from that comparison. These figures alone cannot establish equal accuracy.

## The MCP server's request

`POST /mcp` (streamable HTTP, stateless), with one of two proofs of who asks, never in the address:

- **an access token**, which the application gets by itself: a `401` names the metadata of this server, the metadata names
  our sign-in (Neon Auth's OAuth server), the person signs in and agrees on the site (`/autoriser`, `docs/COMPTES_SITE.md`
  section 18). Nothing to copy: the plugins use this;
- **a personal key**, `Authorization: Bearer agonetic_…`, made and revoked in « Mon compte » (`/account/keys`,
  `backend/account/src/front.mjs`), for a client that has a field for it.

A read the plan does not open says « hors de l'offre de ce compte », without the plan that would: a store refuses a
plugin that recommends one. The site's assistant does name it.

A token opens the server only for an application its account let in on `/autoriser`; « Déconnecter », in « Mon compte », ends
it at the next request, whatever its token still says (`backend/account/FAILURE_MODES.md`, section 20).

**Against copying.** Beside the calls, each account has a number of different players, clubs and matches it may be given a day and
a month (`MCP_RECORDS`, `dashboard/shared/assistant-plans.js`): `src/mcp/records.mjs` finds them in the answer, the account store counts them
before the answer leaves (FAILURE_MODES.md, M37 to M42).

**The charts.** A ranking comes with the site's own chart, which Claude and ChatGPT show in the conversation (MCP Apps, the
specification of 2026-01-26). Their page is `src/mcp/view/`, built from the site's chart and its words in the 8 languages into
`src/mcp/chart-view.mjs`, which is committed. After a change of either: `node backend/assistant/src/mcp/view/build.mjs`.

## The settings

Read from the function's environment (`infra/aws/account-ai.yaml`). A missing or invalid one makes every request answer
`503 NOT_CONFIGURED`, and the cold start logs its name, never its value.

| Setting | Assistant | MCP | Value |
|---|---|---|---|
| `VEGA_RELEASE` | yes | yes | The release, as every function |
| `VEGA_NEON_AUTH_URL` | yes | no | The site's Neon Auth address: it verifies the session |
| `VEGA_PASS_KEYS`, `VEGA_PASS_KEY_CURRENT` | yes | yes | The keys that sign a pass, the account API's own |
| `VEGA_ACCOUNT_STORE_FUNCTION` | yes | yes | The name of the store's function |
| `VEGA_READ_ORIGIN` | yes | yes | The read API's address (CloudFront), an exact `https` origin |
| `VEGA_SITE_ORIGIN` | no | yes | The site's address, in front of the pages a tool names |
| `VEGA_ANTHROPIC_API_KEY` | yes | no | The key that pays for the answers |
| `VEGA_ASSISTANT_MODEL` | optional | no | `claude-sonnet-5-6` when absent |
| `VEGA_ASSISTANT_EFFORT` | optional | no | `low` when absent |
| `VEGA_MCP_ADDRESS` | no | yes | The public address of the server, as a client types it |
| `VEGA_MCP_ISSUER` | no | optional | The OAuth issuer; absent, only personal keys are accepted, and no plugin can sign in |

The two entries are `lambda/assistant-index.mjs` (an answer in stream: `RESPONSE_STREAM`) and `lambda/mcp-index.mjs`
(`BUFFERED`).
