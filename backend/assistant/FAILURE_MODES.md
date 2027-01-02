# The assistant and the MCP server: what can go wrong

Each line names a way to fail, what happens then, and the test that holds it (`test/`).

## 1. The read API behind the tools

`src/tools/api.mjs`, `test/tools.test.mjs`; the same tools on the real handler and its seeded base:
`test/tools-contract.test.mjs`.

| # | What can go wrong | Expected outcome |
|---|---|---|
| A1 | A tool opens what the reader's plan does not. | Each read carries a pass signed at the reader's own level: the gate before the cache refuses it, as in a browser. The model's words change nothing. |
| A2 | A read, or a part of it, is reserved to a higher plan. | The model is told which plan opens it, nothing else (the MCP server names no plan: M22). |
| A3 | A publication changes under a read (409), or the base is cold (503). | Asked once more; then « indisponible », never a third time. |
| A4 | An answer over 2 MB, slower than 8 s, or that is not JSON. | A read that failed, as A3. |
| A5 | The person leaves during a question. | The reads stop, and nothing more is asked. |
| A6 | A model gives an address, a path or a query of its own. | No tool takes one: an identifier has a strict form, the origin is a setting, a redirect is an error. |
| A7 | A player, a season or a team Agonetic does not hold. | Said so, with what exists when it helps (the seasons, the competitions of that name). |
| A8 | An input outside a tool's schema, an unknown tool. | Refused before any read. |
| A9 | A schema that lets an unknown field through. | Every schema is closed. |
| A10 | « Lyon » means Lyon La Duchère, « Nice » finds no OGC Nice, « Man City » nothing at all: the site's search gives four clubs, by the alphabet. | The clubs' directory completes it: the names that answer the most words, then the Power Ranking. Nicknames and French names are translated first. A person's name asks for no directory. |
| A11 | A player's season cut at 25 matches: 13 goals said for the 34 of Salah in 2024/2025. | Request pages of 100 fixtures from the same publication, verify the distinct total, and count only completed appearances. |
| A12 | « The next match » is the 15:00 one when another starts at 12:30: the read puts a day's matches by identifier. | The tool reads the day whole, sorts by kick-off, then keeps what was asked. |
| A13 | A free account's figure is given as the whole when its plan holds a part back, or the answer hides that there is more. | The public half alone is asked for, and the result carries one line that says what is left out. |
| A14 | A tool decides by itself what a plan may read. | A reserved statistic is asked in full and the gate alone answers: the plans' split lives in one place (`plan-access.js`). |
| A15 | A tool is asked « Vitinha », a name two players carry, or « Paul Martin » when the base only has « P. Martin ». | Nobody is guessed: the tool gives who they are, with their clubs, and the model asks again, with the club when the question says it, or asks the reader. A name that is one player's alone is read at once, and the others who carry it are named beside the answer. A club is the strongest the name means, the next ones named too. |
| A16 | « Manchester City » is the women's team: they have a Power Ranking of their own, where they are second. | The men's club comes first, unless the question says women, in any of the site's languages. |
| A17 | A match is asked by its clubs, and the tool answers another. | The last one played, or the next for a forecast, unless a day, an opponent or `quand` says which; none, it says so and names the calendar. The answer always carries both clubs and the date. |
| A18 | Every five minutes a reader waits for the catalogue of seasons to be read again. | It is read again beside the question, which has the one held, an hour old at most. |
| A19 | The model writes a link to a competition's page that no tool gave: it is cut, and the reader has none. | A ranking and a list of matches give the page of the one competition they are of. |
| A20 | A figure is repeated without what it measures (« +25 »), or a ranking asked from a round still to come is last season's without a word. | The field's name says it (`variation_elo_depuis_le_debut_de_saison`), and `remarque` says which season was read. |
| A21 | A list cut among equals: « quatre joueurs à 6 buts » when they are six (the series of 31 December). | Equals share their place, and the result names those left out with the last line's figure. |
| A22 | A projection has two places for a club, by its points and by where it ends most often, and the model mixes them. | `rang` is the site's order; the other is named for what it is (`place_la_plus_frequente`). |

The tools stop after twenty API pages, or earlier on an incomplete or changing publication.
They refuse the request instead of assigning totals to a partial season. The player and club calendar tests
use the same season selection as the site. Match checks cover each published eleven, incomplete lineup
forecasts, open-ended score groups, dismissals and shootouts. Run the tests on both backends with
`python3 backend/ci/run_suites.py backend/assistant/test/tools-contract.test.mjs backend/assistant/test/club-calendar.test.mjs`.

## 2. Who asks, and what they have left

`src/agent/handler.mjs`, `test/assistant-handler.test.mjs`. The counting itself is the store's: `backend/account/FAILURE_MODES.md`,
section 18.

| # | What can go wrong | Expected outcome |
|---|---|---|
| U1 | A question is answered without being counted, or read above the reader's plan. | It is opened on the account's week before the model is called, and closed at its cost. The reads carry the level the store gave. |
| U2 | The week is used up. | `429 QUOTA_REACHED` with the plan and the Monday it opens again. Nothing is spent. |
| U3 | The store does not answer, or the account was erased. | `503 STORE_UNAVAILABLE`, `410`: never an open door. |
| U4 | Nothing was answered: the model's service failed, was too long, or declined. | The question is given back, and the reader sees it in `used`. Past five in a day that cost something, it counts, and `refunded: false` says so. |
| U5 | The store fails while the question is closed. | Tried twice. `used` never says given back what was not, and the log says `closed: false`. |
| U6 | The reader leaves midway. | The model is stopped. The question stays counted once the model was asked: asking and leaving would be free otherwise. Left before that, it is given back. |
| U8 | The reader stops each answer just before its end: the API says what a turn wrote at its end alone. | A cut answer counts as an ordinary one at least (`QUESTION_HELD`). |
| U9 | The model is changed for one whose price is not known here, and its questions count for nothing. | A model without a price in `src/agent/cost.mjs` closes the assistant, and the cold start says so. |
| U7 | The current season cannot be read. | The model answers without being told it: its tools take the current one by themselves. |

Not held by a test: Lambda does not tell a function that its reader left, so there U6 only stops at the end of the
answer or of the time (L15).

## 3. The model and its loop

`src/agent/prompt.mjs`, `src/agent/loop.mjs`, `test/agent-loop.test.mjs`: the real SDK in front of a server that speaks as the API
does. What the model says, no test holds: `eval/` measures it.

| # | What can go wrong | Expected outcome |
|---|---|---|
| L1 | A date or a plan in the rules loses the kept prefix, and every question pays the tools in full. A parameter the model refuses. | The rules and the tools never change; what does comes after them. No sampling, no forced call, no thinking switched off. |
| L2 | The conversation is edited between two turns: the API refuses the thinking that follows. | It only grows, and each turn goes back as it came. |
| L3 | Several tools asked together, answered apart. | Read together, answered in one message. |
| L4 | A question reads without end. | Twelve calls. The next ones are refused, the model is told to answer, and then cannot read any more. |
| L5 | A tool's input is cut, malformed or outside its schema. | Never read. It comes back as received, so the model can ask again; not JSON at all, the turn is sent once more. |
| L6 | « Je regarde… » stays above the answer. | Words before a call are taken back (`reset`). |
| L7 | A fault of ours in a tool. | « Indisponible » for the model, the exception's name alone in the log. |
| L8 | A result of a size nobody expected. | Refused whole past 24,000 characters: a cut table would be read as a full one. |
| L9 | The answer is cut by its length. | Shown, with `stop: length`. Cut before its first word, the turn is sent once more with twice the room. |
| L10 | The service declines, sometimes after a few words. | They are taken back, no tool of that turn runs, `stop: refused`. |
| L11 | The model declines, and the API hands the question to an older one. | Never: the latest models alone (the owner's choice, 25 December 2026), so no `fallbacks` is sent. The reader is told it cannot answer (L10). |
| L12 | An empty answer, a schema not met, a pause, a stop this code does not know. | Sent once more, a pause resumed three times at most; then `ASSISTANT_NO_ANSWER`. |
| L13 | The API refuses. | Our fault (key, credit, request): `ASSISTANT_UNAVAILABLE`, no retry offered. Its load: `ASSISTANT_BUSY`, after the SDK's own two retries. |
| L14 | The stream breaks midway. | The text is taken back and the turn sent once more. One such retry in a question, whatever the cause. |
| L15 | An answer that never ends. | 140 seconds for the whole question: what is shown stays (`length`), nothing shown is `ASSISTANT_TIMEOUT`. |
| L16 | The reader leaves. | The turn and the reads stop, nothing more is asked. |
| L17 | The model makes up a page's address. | `src/agent/links.mjs`: a link leads to a page a tool gave, or whose identifier it gave. Any other keeps its words alone, and the log counts it (`cutLinks`). |
| L18 | A player, a club or a match is named without its link: the model forgot it, or its tool gave the club's name alone. | `src/agent/names.mjs`: each name the tools gave opens its page, the first time it is written and in every line of a table; the club of a row has the page its read gave. The same links however the text is cut. |
| L19 | A link on the wrong person: « Mbappé » in « Ethan Mbappé », « Paris » in « Paris FC », « Como » which is also a word, « en France », two players named Suárez. | Whole names alone, not beside another word with a capital; never a country; nothing for a name that means two pages. |
| L20 | The reader waits before a list of tools and does not see what they gave. | `read` ends each step, with the first names it found and their pages; kept with the turn. |
| L21 | The follow-up questions show in the answer, half written, or after an answer cut short. | `src/agent/next.mjs` takes their block out of the stream, whatever the pieces: three at most, 120 characters each. Sent at the end of a whole answer alone. The block alone is no answer. |
| L22 | A favourite's name, which the reader's own browser wrote, passes for an instruction, or reaches a log. | Letters, figures and a few signs alone, after the kept rules, said to be data. The log holds none. |
| L23 | A tool asks the model for more (a file to write), and the weekly limit does not see it. | `spend(usage)` adds it to the question's own, at once, so a tool that then fails is counted too. Only a tool of `OWN_TOOLS` may: the MCP server has none of them. |
| L24 | A long search eats a reader's week in one question. | Past 0.08 dollar it reads nothing more, and answers with what it has. |

The earlier turns are the browser's word. A person can write a false answer into them: they mislead themselves alone,
since no tool writes, and each read is still judged by the gate.

## 4. The assistant's HTTP answer

`src/agent/handler.mjs`, `src/agent/http.mjs`, `lambda/assistant-index.mjs`, `test/assistant-handler.test.mjs`.

| # | What can go wrong | Expected outcome |
|---|---|---|
| W1 | What stands on the way keeps the answer until its end. | `text/event-stream`, `no-transform`, a first line at once. |
| W2 | A body too large, of another form, in another language, with a field too many. | Refused before the store and the model are asked. An earlier turn longer than 4,000 characters is cut, not refused. |
| W3 | An event that is not a request; a Function URL that sends the status late. | `400`; the status and the headers go before the first byte, a refusal with its own. |
| W4 | A long silence closes the connection. | A comment line every ten seconds. |
| W5 | Another site's page asks in the reader's name. | No CORS header, no preflight answered: only a server can ask, with the session's token. |
| W6 | A setting missing or wrong. | `503 NOT_CONFIGURED`; the cold start logs its name, never its value. |
| W7 | A log keeps a question, an answer, an account, an address or a token. | Never: how it ended, the tools' names, the tokens, the time, the models. |

## 5. The MCP server

`src/mcp/`, `test/mcp.test.mjs` (a real client on a real port, through the Function URL's adapter);
`test/mcp-store.e2e.test.mjs` (the real store and the account API's front).

| # | What can go wrong | Expected outcome |
|---|---|---|
| M1 | A client of 2025, or of the revision of 2026-07-28. | Both connect, list and call. No session: any copy of the function answers any request. |
| M2 | An answer copied out of the site loses its source. | Each page is a full address of the site. |
| M3 | No key, half a key, another scheme. | `401` with `WWW-Authenticate`, before the store is asked. |
| M4 | A key put in the address (`?key=…`), where proxies and histories keep it. | It opens nothing. |
| M5 | A key unknown or revoked, an erased account; an account without a level. | `401`; `403 LEVEL_REQUIRED`. The plan is read again at every request, and each read is judged at it. |
| M6 | The hour's or the month's calls are spent. | The call answers `isError` with the limit in words: the model can say it. Nothing is read, listing still works. |
| M7 | Several calls in one message list. | Each counts; 10 messages at most. |
| M8 | The store does not answer. | `503` with `Retry-After`: never an open door. |
| M9 | claude.ai has no field for a key: it asks for OAuth. | With `VEGA_MCP_ISSUER`, the metadata names the issuer and its tokens are accepted beside the keys. |
| M10 | A token of the site's session, of another server, of another issuer, past, or unsigned. | `401`. The audience is this server's exact address. |
| M11 | No issuer set. | No metadata (`404`), and no token is accepted: keys alone. |
| M12 | The issuer cannot be read. | `503` for a token, the keys go on. Its key set is kept 10 minutes. |
| M13 | A log keeps a key, a token, an account or what was asked. | Never: the method, the tool's name, the status and the time only. |
| M14 | A page of another site drives a client on the person's machine (DNS rebinding). | An `Origin` other than the site's is `403`; a program sends none. |
| M15 | Another method, type or size; a body that is not JSON. | `405`, `415`, `413` (64 KB), `400`. |
| M16 | A client opens a stream to hear of changes. | Refused at once: nothing changes here, and the function would wait for its end. |
| M17 | A wrong input, or a fault of ours in a tool. | Said to the model as an error of the call; a fault is logged, never detailed to the client. |
| M18 | A setting missing or wrong. | `503 NOT_CONFIGURED`; the cold start logs its name, never its value. |
| M19 | A key is revoked while a client is connected. | Its next request is `401`. |
| M20 | A plan ends. A token names an account the site has never seen. | The next request reads at the free level. A person who signs in for the first time from their application is a free account. |
| M21 | Somebody who signs up from the application has never opened the site. | Accepting on `/autoriser` makes their account; they are counted like any other free one. An erased account stays closed. |
| M22 | An answer, a refusal or a tool's description names, compares or recommends a paid plan: ChatGPT's rules refuse the plugin. The application asks for a name and an e-mail it has no use for. | « Hors de l'offre de ce compte », and nothing more. The metadata lists one scope, `openid`; the client adds `offline_access` to stay connected. |
| M23 | The paywall is off while the server is on: the reserved figures would answer a free account. | The Deploy refuses (`test_assistant_deploy.py`). Turned off later by an `api` Deploy, nothing stops it (`DEPLOYMENT.md`). |
| M24 | A person let in the wrong application, or no longer wants one. | « Mon compte » lists them, each with « Déconnecter »: its next request is `401`, and the application asks to sign in again. A token of an application the account never let in is refused the same way (`backend/account/FAILURE_MODES.md`, section 20). |
| M25 | A person does not know what to ask. | Five questions ready to pick (`src/mcp/prompts.mjs`), filled in or not. Reading them counts no call. |
| M26 | A ready question names a tool that no longer exists, or asks for a bet or a plan. | A test holds each one to the tools, and to the words the stores refuse. |
| M27 | The chart of a read weighs on the model, or the model reads two versions of the same figures. | The chart travels in the result's `_meta`, which the application hands to the page alone; the figures the model reads are unchanged. |
| M28 | The chart shows what the account's plan does not open. | It is made from the same read, at the same level: a figure kept back is in neither. |
| M29 | The page of the charts loads or sends something, or an application keeps the page of an older version. | One document, nothing outside itself, and it asks for no permission. Its address holds its version; an older address gives the page of today. |
| M30 | A chart in a language, or on a statistic, that has no words. | The site's own words, in the 8 languages; `tests/chart-view.test.mjs` refuses a page older than its sources. |
| M31 | In the application, the page is cut, keeps an empty frame, or opens an address by itself. | It says its height at each change, takes none when there is nothing to draw, follows the application's language, light or dark, and asks it to open the site's pages (`tests/e2e/mcp-chart.e2e.mjs`, with the official bridge). |
| M32 | The private beta: its site stands behind Vercel's sign-in, which no application passes. | The address given is the function's own, and the Deploy accepts that one beside the site's. The pages a tool names stay the public site's. |
| M33 | The application knows that a tool draws, and never opens the page: Claude drew its own chart (31 December 2026, the first real call). After the call it asked for the list of resources, which did not name the page, and stopped there. | The list names the page of today, the server says that it draws (`io.modelcontextprotocol/ui`), and the result names the page again. Seen in Claude the same day, once deployed. In the log, a `resources/read` follows the first `tools/call` that draws. |
| M34 | The application shows a letter or a globe where our logo should be. | Beside a tool, Claude shows the icon that Google knows for the domain of the server's address (its last two names): ours for `agonetic.com`, none for AWS's (read on 31 December 2026), so the private beta has none until the server has our address. On the chart, it shows the one the server declares: a PNG of 128 pixels written in the answer, under 10 KB; seen in Claude on 1 January 2027, beside the tool's name above the chart. ChatGPT asks for a picture in the form that adds a server by hand. |
| M35 | A tool that only Agon has loads the model's client, and the MCP server carries it: its package goes past the 288 KB that `infra/aws/package_api.py` allows (426 KB on 31 December 2026), and no Deploy can leave. | Agon's own tools are listed in `src/agent/tools.mjs`, which the server never loads: 244 KB. The test follows the server's imports. |
| M36 | A comparison drawn in the application gives figures without what they are counted by: « Buts » 1.09 and 0.96 above an answer that says 25 and 22 (Claude, 1 January 2027). The page drew it as a ranking of several statistics, which have no such need. | The head says the criterion shown and its base (« Buts · Par 90 min »), then the position, the competitions, the season and the fewest minutes; a line pointed at says its place. The average of a championship and the player to replace are named. Same words as the site's own table. |
| M37 | A program copies the data through the server. The calls were counted, not what they gave: a free account's 500 a month, at up to 100 players each in the chart, were most of a season's 15,600. | Each account is given so many different players, clubs and matches a day and a month (`MCP_RECORDS`), each counted once a season, in the text as in the chart. The chart that leaves the site holds 50 lines. |
| M38 | Counting what an account was given tells what it read. | The server sends the store places taken (a hash that differs for each account), never a name or an identifier; several records share each place. |
| M39 | The limit is reached; the store fails between the read and the count. | The answer is withheld, and the limit said in words, without a plan (M22). Not counted is not given. One e-mail to the owners (`vega-v2-account-mcp-copy`); the log does not say which account. |
| M40 | Several calls in one message list take the store's copies from the sign-ins. | Counted one after the other. |
| M41 | A program asks everything at once, so that no count stands in the way yet. | The count and its check are one transaction under the account's lock: it gets the limit, and the one answer that reaches it. |
| M42 | A person who follows the same club all day is taken for a program. | What was read already counts nothing. 52 varied questions, charts included, were 630 records (1 January 2027): about 12 each. |

Not stopped: somebody with many accounts, who gets a day's records on each (the e-mail tells of it), and the site's own
read API, which has no limit per visitor since its firewall is off (29 December 2026).

The whole sign-in, from the address alone to the first figure, then « Déconnecter » and coming back, runs in
`tests/e2e/accounts/plugin.e2e.mjs` on Better Auth's own OAuth server, at the site's address and at the function's own.
Neon's own signed Claude in on the beta, up to the first figures (31 December 2026); ChatGPT and Gemini are not tried.

A Function URL renames `WWW-Authenticate` to `x-amzn-Remapped-WWW-Authenticate` on a `401` (seen on 31 December
2026). The site's relay of `/mcp` gives it its name back (`dashboard/frontend/src/server/mcp-proxy.js`). At the function's own address (M32) a client
finds the sign-in without it, at the metadata's usual path: played by the same rehearsal, and Claude does.

## 6. What the tools never give

`test/tools.test.mjs`, `test/mcp.test.mjs` (M2).

| # | What is left out | Why |
|---|---|---|
| E1 | Market values, contracts, preferred foot; photos, crests and any provider's address. | Transfermarkt's, or not ours to hand over. The fields are read with the rest of a profile and dropped in the tool. |
| E2 | Bookmakers' odds, football-data.co.uk's archives, transfers, injuries, UEFA's and FIFA's coefficients, the operators' routes, any read in bulk (`whole=1`). | No tool asks for them. |
| E3 | OpenLigaDB's matches (ODbL) and the open cups' (OpenFootball, Fjelstul's World Cup Database, CC BY-SA). | Shown in the site with their credit; left out of the MCP server, which hands the data over. The season's record and the world ranking stay: they are Agonetic's own calculation. |

Open: PitchAPI's written agreement, for a paid display (the assistant) and above all for a copy handed to a third party
(the MCP server). The server stays closed until then (`DEPLOYMENT.md`).

## 7. The chart of an answer

A tool that ranks can be asked for its lines « en graphique » (`graphique`, a field of the assistant alone). They go to the
page as an event, from the read itself: the model sees a few of them, and types none again. `src/tools/chart.mjs`,
`src/tools/rounds.mjs`; `test/tools.test.mjs`, `test/agent-loop.test.mjs`, `test/tools-contract.test.mjs`; on the page,
`tests/assistant-chart.test.mjs` and `tests/e2e/assistant-entry.e2e.mjs`.

| # | What can go wrong | Expected outcome |
|---|---|---|
| G1 | « À partir des quarts » asked of a read that knows dates alone. | The first day of that round, taken from the matches played. A round begun the day the one before ends (a World Cup) counts a few matches too many, and the answer says how many. |
| G2 | The round is still to come this season; the competition has none; two competitions are named. | Nobody named a season: the last one that reached it, and the answer names it. Otherwise a refusal, before any read of players. |
| G3 | A chart nobody asked for, the same one five times, or one for a list that cannot be drawn (three lines at least, nothing under zero, the highest first). | None, two at most, none; the model is told whether it shows, so that it writes the list itself when it does not. |
| G4 | The page is given more than the model read: a figure outside the plan, a photo, a provider's address. | The same read, under the same pass, and the same few fields. |
| G5 | `graphique` reaches the MCP server, which has no page, or a tool's own input. | It is in the assistant's schema alone, and taken off before the read. |
| G6 | The best by 90 minutes are ranked from the best totals of a longer list. | Offered only when the chart holds every player. |
| G7 | Raising the minutes empties the chart. | The slider stops while three lines are left, ten when the list is longer than the chart. |
| G8 | « 1 » above « 0,75 » and « 1,125 »; an order that changes from one drawing to the next. | One number of decimals for a measure; at the same figure, first the one who played the least. |
| G9 | A measure or a round has no name in a language. | Checked for the 8. |
| G10 | A small chance becomes impossible or a near certainty becomes certain. A change from 100% disappears or runs off the chart. | The tools retain the numeric probability near either end. The site, shared picture and embedded chart show a bound where the percentage needs more precision. Both labels fit on a phone. |

## 8. The conversation kept in the account

Written on 31 December 2026 with the list of past conversations. What the base does with a turn is `backend/account/FAILURE_MODES.md`,
section 19. Tests: `test/assistant-handler.test.mjs`.

| # | What can go wrong | Expected outcome |
|---|---|---|
| H1 | What is found again is not what was shown: words taken back by `reset`, a chart or a read missing. | The turn is put together from the very events sent to the reader. |
| H2 | The turn cannot be kept (the store fails, the conversation was deleted). | The answer ends as usual, with `kept: false`; tried twice under the question's receipt. |
| H3 | A failed or declined question fills the list with nothing. | Kept only when something was answered. Stopped by the reader, up to where it stopped. |
| H4 | A page that knows nothing of conversations (published before this function, or a program). | Without a name, nothing is kept, and nothing else changes. |
| H5 | The page is published before this function, whose older version refuses the new field. | The function goes first (`DEPLOYMENT.md`). |

| H6 | A match's hour is told in UTC, or converted by the model, which gets some wrong. | The page says its time zone (`x-vega-zone`, a header an older function ignores), and the tools' hours are given to the model already in it (`agent/zone.mjs`); without one, or with one that does not exist, the answer says UTC. |

## 9. « Et si… ? »: a season replayed, a player elsewhere

Written on 31 December 2026 with `simuler_saison` and `simuler_transfert`. Both compute in the function, from reads the site already
makes: no new statement on the base. Tests: `test/replay.test.mjs`, `test/scenarios.test.mjs`, `test/tools-contract.test.mjs`,
`tests/assistant-chart.test.mjs`.

| # | What can go wrong | Expected outcome |
|---|---|---|
| X1 | Our replay and the published projection give two different « before ». | « Before » is the published one, to the figure; « after » is that one moved by what the two replays, drawn alike, differ by. Checked on 31 December 2026 against 32 competitions: 0.5 point at most for a club in every simple league and league phase whose results were all counted. |
| X2 | A result is imposed with a score that does not go with it, or always the same one. | The score is drawn among those that give the result, at their own rate, for the goal difference. |
| X3 | What is imposed is worth more, or less, than the points it brings; the other clubs move by chance alone. | The same draws before and after: a club that nothing touches keeps its points. The imposed results teach the model nothing new about the club, as on the site. |
| X4 | A chance above 100 % or under 0 %; a title given to a club that can no longer win it. | The published chance is moved in odds, which stay between the two; what no replay gives is 0, and under 0.1 % is said « moins de 0,1 ». |
| X5 | Two wishes for one match; « its next three » when two are left; a club of another competition. | A wish takes the matches the ones before it left. A contradiction, or more matches than are left, is refused with the reason. |
| X6 | A player's worth moves his club's results by more than the published swap says. | The level gained or lost is the swap's own, added to every match left, for the club he joins and for the one he leaves. |
| X7 | The calendar and the projection do not count the same season: play-offs, points halved, two tournaments (Liga MX: 7 points apart). | More than one point apart on average, or other clubs: refused, and the answer says so. |
| X8 | A result came in since the projection was computed. | « Before » is then our own replay, and the answer says that the site's page may differ until it is computed again. |
| X9 | A postponed match has no published chances, or stands twice in the calendar. | Counted once, its chances estimated from the two clubs' other matches; the answer says how many. |
| X10 | The plan keeps the chances of each place back (free), or the transfer itself (free, Plus). | Points and rank alone, and the model is told what is reserved; the transfer is refused before it is computed. |
| X11 | A bar « after » shorter than « before » reads as a rise, or its figure covers the line. | One scale for both; what is lost stays pale up to the line of « before »; two figures that read the same are written once. |

## 10. The match dossier

« Prépare-moi Brest – Marseille »: Agon writes a page of the site that anyone may open by its link (`dossier_match`, one of
`OWN_TOOLS`). The figures are read (`src/dossier/facts.mjs`), a second call to the model writes from them (`write.mjs`), the
whole is kept (`tool.mjs`; `backend/account/FAILURE_MODES.md`, section 21) and read back by `GET /assistant/dossiers/<id>`.
Tests: `test/dossier.test.mjs`, `test/assistant-handler.test.mjs`. What it costs: `eval/dossiers.mjs`.

| # | What can go wrong | Expected outcome |
|---|---|---|
| D1 | The page and its text give two figures for one thing; a shootout counts as shots. | One read makes both: `content` for the page, `told` for the model. A shootout is left out. |
| D2 | A text says who is injured, from Transfermarkt's list, or puts an absent player forward. | The model never sees that list. An absent player is not a key player; the page shows the site's own list, as it is that day. |
| D3 | A Pro reader's dossier shows a paid figure to whoever has its link. | It is made of public reads alone, whatever the plan (a test holds each address to it). |
| D4 | The match has begun; the clubs have no season here; the forecast or the table is missing. | Refused in words; a missing half leaves its part out. |
| D5 | The model makes up a figure, computes one, or gives a club the other's; it writes a link, Markdown, an emoji. | Each text is read before anyone sees it: a figure is in the data, and in a sentence that names one club, that club's or the match's. Figures in letters are not seen: the instructions refuse them, « un but » apart. |
| D6 | What the reader typed ends up on a page others open. | The writing call has the instructions and the figures, nothing of the question. |
| D7 | One text does not pass. | That text alone is written again, once, with the reason; still wrong, its part keeps its drawing and has no text. |
| D8 | The model refuses, is cut, or gives no valid title; the API is down. | No dossier, and Agon says so. What was spent counts. |
| D9 | The same match is paid for each reader who asks; a dossier with yesterday's figures. | The same figures, language, model and instructions within a day: read, for nothing. Another figure: a new one, and the old link stays as it was. |
| D10 | « Prépare-moi toute la journée » empties a week. | One new dossier a question. |
| D11 | Another application has dossiers written at our expense. | The MCP server does not have the tool. |
| D12 | The public read says who asked, tells one identifier from another, or takes the copies the questions need. | Match, language, day and content alone; `404` for any other address. The site keeps each one for a day, since none ever changes. |
| D13 | A cup won on neutral ground becomes a win « on this ground »; a figure is said without its club. | Each meeting is given with its competition, the instructions say that its ground is unknown, and that a sentence names whose its figures are. |
| D14 | The shots and the form are not of the same matches: « 11 goals » beside six results that hold 12. An own goal, which has no xG, took its whole match out; a cup match had its xG in one part and « not measured » in the other. | Both parts take the same six matches. A match's shots count when each has its xG and every goal of the score is among them; the page gives each club's count. A match without the clubs' xG takes that of its shots. One total of xG is told, the shots'. |
| D15 | A competition is shown under the source's misspelling (« Trophee Champions »). | Its own name, in `facts.mjs`. |

## 11. A player to find, and why a club concedes, scores or wins less

Written on 31 December 2026: `chercher_joueurs`, `joueurs_ressemblants`, `comparer_joueurs` (`src/tools/recruiter.mjs`), then
`analyser_club` (`src/tools/investigation.mjs`). Tests: `test/recruiter.test.mjs`, `test/investigation.test.mjs`,
`test/tools-contract.test.mjs`, `tests/assistant-chart.test.mjs`. The base's side of the search: `backend/api/test`.

| # | What can go wrong | Expected outcome |
|---|---|---|
| E1 | Players of several positions are ranked on one scale. | Each figure is placed among those of the same position; the average of these places sorts the list. |
| E2 | The player to replace, or his own club's, is proposed in his place. | Left out; his own line is beside the others, marked. |
| E3 | The search gives a market value, a wage or a contract. | None is read: Agonetic does not hand them to an AI (section 6). |
| E4 | Nobody meets the criteria, or somebody has too few minutes to be measured. | Said, with what to loosen; whoever is not measured is named, never placed. |
| E5 | A free account, here or through another application, gets a part of it. | Both start with Plus, refused by the gate itself; age and fit on a likeness need Pro. |
| E6 | A « why » is answered with a likely story. | The gap to the championship's average is shared out whole among its causes (how many shots, how good, how well struck, the keeper, own goals), so the parts add up to it. |
| E7 | A club is compared with others that played something else: a cup's first rounds, another competition. | One championship or one league phase, the same for every club, as the club's page counts it. |
| E8 | An own goal is counted for the wrong side; a match without its shots passes for one without a goal. | An own goal counts against its author's team; only the matches whose shots give the whole score are shared out, and their number is given. |
| E9 | Luck passes for a fault of the club. | The part due to finishing or to the keeper is apart, and the instructions say that under twenty matches it may be chance. |
| E10 | A bar grows with the goals conceded, and reads as good. | A longer bar is always a better place among the clubs, and the line under the chart says so. |
| E11 | The first page of a long list comes from the edge under an older publication: the next one is refused, for as long as a minute, all evening on a match night. | The list starts over, twice at most, with pages that the edge does not hold (`src/tools/population.mjs`). Seen on 31 December 2026 on Ligue 1. |
