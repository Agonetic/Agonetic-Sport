// The assistant's page (/agon) and the MCP server's keys, browser side: src/services/assistant-text.js,
// assistant-client.js, src/i18n/assistant-server.js. The answer is a model's text, so it is held as a stranger's:
//  T1 a link leads to a page of the site only: another site, another scheme, « // » or « /\ » stay words. No HTML.
//  T2 paragraphs, titles, lists and tables are read; a row short of a cell keeps its columns; figures are marked.
//  T3 while it is written, half a link and a table without its rule are not shown as symbols.
//  C1 events cut anywhere, CRLF, comments and unreadable data do not lose the others.
//  C2 a refusal is thrown with its details; an answer cut before its end is an error that may be tried again.
//  C3 what is told again: answered turns only, six, bounded, never half of a character.
//  M1 the MCP server's addresses reach their rewrite (next.config.mjs) when it is on, whatever the language; off, they
//     are pages that do not exist. /agon is a public page of the visitor's language.
//  A1 /agon/<a conversation's name> has the page that waits for it; another word after /agon is a page that does not exist.
//     The site's own path to it is never an address.
//  Q1 the question a player's or a match's page opens the assistant with: read from an address, so bounded, and null
//     when the address asks nothing. Once asked it leaves the address, where the site's season stays.
//  L1 every language has every text, with the same holes; the tools named are the assistant's own.
//  L2 the keys' texts are in every language's file, and every one the panel reads exists.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { blocksOf, inline } from "../dashboard/frontend/src/services/assistant-text.js";
import { TURNS_TOLD, askAssistant, eventsOf, historyOf } from "../dashboard/frontend/src/services/assistant-client.js";
import * as assistantPath from "../dashboard/frontend/src/services/assistant-path.js";
import { questionAbout, withoutQuestion } from "../dashboard/frontend/src/services/assistant-about.js";
import { assistantCopy, assistantPlansCopy } from "../dashboard/frontend/src/i18n/assistant-server.js";
import * as i18nConfig from "../dashboard/frontend/src/i18n/config.js";
import * as accountSwitch from "../dashboard/frontend/src/services/account-switch.js";
import * as homePrefs from "../dashboard/frontend/src/services/home-bootstrap-preferences.js";
import * as viewPages from "../dashboard/frontend/src/services/view-pages.js";
import { compile } from "./support/render-component.mjs";

const { SUPPORTED_LANGUAGES } = i18nConfig;
const { conversationAt, conversationPath } = assistantPath;
const FRONTEND = new URL("../dashboard/frontend/", import.meta.url);
const read = (path) => fs.readFileSync(new URL(path, FRONTEND), "utf8");
const holes = (text) => (text.match(/\{\w+\}/g) || []).sort().join();

test("T1 only a page of the site is a link", () => {
  assert.deepEqual(inline("Voir [Arsenal](/clubs/e/t_1?tab=x) ici"), ["Voir ", { href: "/clubs/e/t_1?tab=x", text: "Arsenal" }, " ici"]);
  for (const bad of ["https://evil.example/", "//evil.example", "/\\evil.example", "/x\\y", "javascript:alert(1)", "data:text/html,x", "clubs", "", "/\t/evil.example"]) {
    const out = inline(`a [mot](${bad}) b`);
    assert.ok(out.every((piece) => typeof piece === "string"), bad);
    assert.match(out.join(""), /mot/);
  }
  assert.ok(inline("![image](/x.png)").every((piece) => typeof piece === "string"));
  assert.deepEqual(inline("<img src=x onerror=alert(1)>"), ["<img src=x onerror=alert(1)>"]);
  assert.deepEqual(inline("**Gras [lien](/x)** et `code`"), [{ strong: ["Gras ", { href: "/x", text: "lien" }] }, " et ", "code"]);
  assert.ok(!read("src/components/AssistantAnswer.jsx").includes("dangerouslySetInnerHTML"));
});

test("T2 the blocks of an answer", () => {
  const blocks = blocksOf("Une phrase\nsur deux lignes.\n\n## Titre\n\n- un\n- deux\n  suite\n\n1. a\n2. b\n\n| Joueur | Buts | xG |\n|---|--:|--:|\n| **A** | 12 | 9,4 |\n| B | 8 |\n\nFin.");
  assert.deepEqual(blocks.map((b) => b.type), ["p", "h", "list", "list", "table", "p"]);
  assert.equal(blocks[0].text, "Une phrase\nsur deux lignes.");
  assert.deepEqual(blocks[2].items, ["un", "deux suite"]);
  assert.equal(blocks[3].ordered, true);
  assert.deepEqual(blocks[4].rows, [["**A**", "12", "9,4"], ["B", "8", ""]]);
  assert.deepEqual(blocks[4].figures, [false, true, true]);
  // Items apart by a blank line are one list, numbered on.
  assert.deepEqual(blocksOf("1. a\n\n2. b")[0].items, ["a", "b"]);
  assert.deepEqual(blocksOf(""), []);
  assert.deepEqual(blocksOf(undefined), []);
  // A bar in a sentence is not a table.
  assert.deepEqual(blocksOf("a | b").map((b) => b.type), ["p"]);
});

test("T3 nothing half written shows", () => {
  assert.equal(blocksOf("Voir [Arse", true)[0].text.trim(), "Voir");
  assert.equal(blocksOf("Voir [Arsenal](/clu", true)[0].text.trim(), "Voir");
  assert.equal(blocksOf("Voir [Arse", false)[0].text, "Voir [Arse");
  assert.deepEqual(blocksOf("| Joueur | Bu", true), []);
  assert.deepEqual(blocksOf("Tableau :\n\n| Joueur | Buts |", true).map((b) => b.type), ["p"]);
});

test("C1 events survive any cut", () => {
  const all = ': ici\n\nevent: step\ndata: {"tool":"match","subject":null}\n\nevent: text\r\ndata: {"text":"é"}\r\n\r\nevent: text\ndata: {rompu\n\nevent: done\ndata: {"stop":"end"}\n\n';
  assert.deepEqual(eventsOf(all).events.map((e) => e.name), ["step", "text", "done"]);
  for (let cut = 1; cut < all.length; cut++) {
    const first = eventsOf(all.slice(0, cut));
    const second = eventsOf(first.rest + all.slice(cut));
    assert.deepEqual([...first.events, ...second.events].map((e) => e.name), ["step", "text", "done"], `cut ${cut}`);
  }
});

test("C1 C2 a question to its end, byte by byte", async () => {
  const bytes = new TextEncoder().encode('event: step\ndata: {"tool":"classement","subject":"Ligue 1"}\n\nevent: text\ndata: {"text":"Été ⚽"}\n\nevent: done\ndata: {"stop":"end","used":6,"resetsOn":"2027-01-04"}\n\n');
  const body = () => new ReadableStream({ start(c) { for (const byte of bytes) c.enqueue(new Uint8Array([byte])); c.close(); } });
  const seen = [];
  let sent;
  const end = await askAssistant({ question: "?", history: [], lang: "fr" }, {
    on: (name, data) => seen.push([name, data.text ?? data.tool]),
    fetch: async (url, init) => ((sent = { url, ...init }), new Response(body())),
  });
  assert.deepEqual(seen, [["step", "classement"], ["text", "Été ⚽"]]);
  assert.deepEqual(end, { name: "done", data: { stop: "end", used: 6, resetsOn: "2027-01-04" } });
  assert.equal(sent.url, "/api/assistant");
  assert.equal(sent.credentials, "same-origin");

  const cut = await askAssistant({}, { on() {}, fetch: async () => new Response('event: text\ndata: {"text":"a"}\n\n') });
  assert.deepEqual(cut, { name: "error", data: { retry: true } });
  const details = { code: "QUOTA_REACHED", scope: "week", resetsOn: "2027-01-04", level: 2 };
  await assert.rejects(
    askAssistant({}, { on() {}, fetch: async () => Response.json({ ok: false, error: details }, { status: 429 }) }),
    (error) => error.status === 429 && error.code === "QUOTA_REACHED" && error.details.resetsOn === "2027-01-04",
  );
  await assert.rejects(askAssistant({}, { on() {}, fetch: async () => new Response("<html>", { status: 502 }) }), (error) => error.status === 502);
});

test("C3 what is told again of the conversation", () => {
  const turns = Array.from({ length: 9 }, (_, i) => ({ question: `q${i}`, answer: `a${i}`, steps: [], stop: "end" }));
  turns[8] = { question: "q8", answer: "", error: {} };
  turns[7] = { question: "q7", answer: `${"x".repeat(3999)}⚽🏆` };
  const told = historyOf(turns);
  assert.equal(told.length, TURNS_TOLD);
  assert.deepEqual(told.map((t) => t.question), ["q2", "q3", "q4", "q5", "q6", "q7"]);
  assert.deepEqual(Object.keys(told[0]), ["question", "answer"]);
  assert.ok(told[5].answer.length <= 4000);
  assert.ok(historyOf([{ question: "q", answer: `${"x".repeat(3999)}🏆` }])[0].answer.isWellFormed());
});

test("M1 the proxy leaves the MCP server's addresses alone, and only while it is on", async (t) => {
  const { proxy } = await compile("../proxy.js", {
    "next/server": {
      NextResponse: {
        next: () => "next",
        rewrite: (url) => ({ to: new URL(url).pathname, cookies: { set() {} } }),
        redirect: (url) => ({ redirect: String(url) }),
      },
    },
    "./src/i18n/config.js": i18nConfig,
    "./src/services/home-bootstrap-preferences.js": homePrefs,
    "./src/services/account-switch.js": accountSwitch,
    "./src/services/relay.js": await import("../dashboard/frontend/src/services/relay.js"),
    "./src/services/assistant-country.js": await import("../dashboard/frontend/src/services/assistant-country.js"),
    "./src/services/assistant-path.js": assistantPath,
    "./src/services/player-matches-page.js": await import("../dashboard/frontend/src/services/player-matches-page.js"),
    "./src/services/relay.js": await import("../dashboard/frontend/src/services/relay.js"),
    "./src/services/view-pages.js": viewPages,
    "./src/services/visitor-offer.js": await import("../dashboard/frontend/src/services/visitor-offer.js"),
  });
  const ask = (path) => {
    const url = `https://app.agonetic.com${path}`;
    return proxy({ url, nextUrl: new URL(url), headers: new Headers({ "accept-language": "de" }), cookies: { get: () => ({ value: "de" }) } });
  };
  const saved = process.env.NEXT_PUBLIC_VEGA_MCP;
  t.after(() => {
    if (saved === undefined) delete process.env.NEXT_PUBLIC_VEGA_MCP;
    else process.env.NEXT_PUBLIC_VEGA_MCP = saved;
  });
  delete process.env.NEXT_PUBLIC_VEGA_MCP;
  for (const path of accountSwitch.MCP_PATHS) assert.notEqual(ask(path), "next", path);
  process.env.NEXT_PUBLIC_VEGA_MCP = "1";
  for (const path of accountSwitch.MCP_PATHS) assert.equal(ask(path), "next", path);
  assert.notEqual(ask("/mcp/autre"), "next");
  assert.equal(ask("/agon").to, "/loc/de/agon");
  const id = "0b9f3c1e-5a77-4d1c-9f39-2a1f0c6f1e55";
  for (const at of [`/agon/${id}`, `/agon/${id}/`]) assert.equal(ask(at).to, "/loc/de/agon/e", at);
  assert.equal(conversationAt(conversationPath(id)), id);
  for (const at of ["/agon/e", "/agon/x", `/agon/${id}/x`, `/agon/${id.toUpperCase()}`, "/assistant"]) assert.equal(ask(at).to, "/loc/de/not-found-page", at);
  assert.equal(ask("/loc/fr/agon/e").redirect, "https://app.agonetic.com/agon");
  // A match dossier (tests/dossier-page.test.mjs, P1).
  for (const at of [`/dossiers/${id}`, `/dossiers/${id}/`]) assert.equal(ask(at).to, `/loc/de/dossiers/${id}`, at);
  for (const at of ["/dossiers", "/dossiers/x", `/dossiers/${id}/x`]) assert.equal(ask(at).to, "/loc/de/not-found-page", at);
  assert.equal(ask(`/loc/fr/dossiers/${id}`).redirect, `https://app.agonetic.com/dossiers/${id}`);
  for (const at of ["/", "/agon", `/clubs/${id}`, undefined, null]) assert.equal(conversationAt(at), null);
  assert.equal(ask("/joueurs/matchs?id=p_ABC123&season=2034%2F2035").to, "/loc/de/joueurs/matchs/e/p_ABC123~2034-2035");
});

test("L1 the texts, in every language", async () => {
  const { AGENT_TOOLS } = await import("../backend/assistant/src/agent/tools.mjs").catch((error) => {
    if (error.code === "ERR_MODULE_NOT_FOUND") return {};
    throw error;
  });
  const flat = (value, at = "") => (typeof value === "string" ? [[at, value]] : Object.entries(value).flatMap(([key, v]) => flat(v, `${at}.${key}`)));
  for (const of of [assistantCopy, assistantPlansCopy]) {
    const reference = new Map(flat(of("fr")));
    for (const lang of SUPPORTED_LANGUAGES) {
      const texts = flat(of(lang));
      assert.deepEqual(texts.map(([key]) => key).sort(), [...reference.keys()].sort(), lang);
      for (const [key, value] of texts) {
        assert.ok(value.trim(), `${lang} ${key}`);
        assert.equal(holes(value), holes(reference.get(key)), `${lang} ${key}`);
      }
    }
  }
  if (AGENT_TOOLS) assert.deepEqual(Object.keys(assistantCopy("fr").tools).sort(), Object.keys(AGENT_TOOLS).sort());
});

test("L2 the keys' texts, in every language", () => {
  const used = [...read("src/components/account/AccountKeys.jsx").matchAll(/"(mcp\.\w+)"/g)].map((m) => m[1]);
  const reference = JSON.parse(read("public/i18n/tools/fr.json"));
  const keys = Object.keys(reference).filter((key) => key.startsWith("mcp."));
  assert.deepEqual([...new Set(used)].sort(), keys.sort());
  for (const lang of SUPPORTED_LANGUAGES) {
    const pack = JSON.parse(read(`public/i18n/tools/${lang}.json`));
    for (const key of keys) {
      assert.ok(pack[key], `${lang} ${key}`);
      assert.equal(holes(pack[key]), holes(reference[key]), `${lang} ${key}`);
    }
  }
});

test("Q1 the question a player's or a match's page writes, in every language", () => {
  const ask = (query, lang = "fr", locale = "fr-FR") => questionAbout(`?${new URLSearchParams(query)}`, assistantCopy(lang).about, { lang, locale });
  assert.equal(ask({ player: "Jean Durand", club: "FC Test", season: "2026/2027" }), "Que faut-il retenir de la saison 2026/2027 de Jean Durand (FC Test) ?");
  assert.equal(ask({ player: "Jean Durand" }), "Que faut-il retenir de la saison de Jean Durand ?");
  const match = { home: "FC Test", away: "AS Essai", date: "2027-08-01" };
  assert.equal(ask(match), "Que faut-il retenir de FC Test – AS Essai, le 1er août 2027 ?");
  assert.match(ask({ ...match, next: "1" }), /^Que faut-il savoir avant FC Test/);
  // The site's own `season` asks nothing, nor does a match without its day.
  for (const query of [{}, { season: "2026/2027" }, { home: "FC Test", away: "AS Essai" }, { ...match, date: "2027-13-45" }, { ...match, date: "demain" }]) assert.equal(ask(query), null);
  // An address can be written by anyone: one line, of a name's length.
  assert.ok(ask({ player: `a\n\n${"b".repeat(5000)}` }).length < 160);
  for (const lang of SUPPORTED_LANGUAGES) {
    assert.match(ask({ player: "Jean Durand", season: "2026/2027" }, lang, lang), /2026\/2027.*Jean Durand|Jean Durand.*2026\/2027/);
    assert.match(ask(match, lang, lang), /FC Test – AS Essai.*2027/);
  }
  assert.equal(withoutQuestion(`?${new URLSearchParams({ ...match, q: "x", new: "", next: 1, season: "2026/2027" })}`), "?season=2026%2F2027");
  assert.equal(withoutQuestion("?player=a&club=b"), "");
});
