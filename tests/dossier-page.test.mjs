// A match dossier's page: /dossiers/<its name> (src/views/DossierPage.jsx, src/server/dossier.js).
//  P1 the address leads to the page, only for a dossier's name; the internal address never shows.
//  P2 no dossier under this name: null (the page says it does not exist). A failure throws: the page never says so then.
//  P3 the absent players of the day: those who miss this match, a suspension without its competition told as such, each
//     player once. A list that could not be read is null, never « nobody ». Once kicked off, the match's own list.
//  P4 the final score, only of a finished match.
//  P5 the page draws what the dossier holds, and holds without what it lacks: no forecast, no meeting, no xG, no section
//     of words. No « undefined », no « NaN », and no sentence for a club whose list is unread.
//  P8 the count of matches whose shots are drawn is each club's own; French writes « 1er janvier », « victoires d’Auxerre »
//     and « qu’un but ».
//  P6 every language has every text, with the same holes.
//  P7 in the conversation, the link alone on its line is a card; among words it stays a link.
import test from "node:test";
import assert from "node:assert/strict";
import * as assistantPath from "../dashboard/frontend/src/services/assistant-path.js";
import * as clubNames from "../dashboard/frontend/src/services/club-names.js";
import * as dossierTexts from "../dashboard/frontend/src/i18n/dossier-server.js";
import * as frenchUsage from "../dashboard/frontend/src/i18n/french-usage.js";
import * as i18nConfig from "../dashboard/frontend/src/i18n/config.js";
import * as shareAddress from "../dashboard/frontend/src/server/share-image-address.js";
import * as assistantText from "../dashboard/frontend/src/services/assistant-text.js";
import detailsFr from "../dashboard/frontend/src/i18n/details-fr.js";
import { dossierNow, readDossier } from "../dashboard/frontend/src/server/dossier.js";
import { React, compile, renderToStaticMarkup } from "./support/render-component.mjs";

// The compiled JSX calls React by its name (support/compile.mjs).
globalThis.React = React;
const ID = "0b9f3c1e-5a77-4d1c-9f39-2a1f0c6f1e55";
const KICKOFF = new Date(Date.now() + 3 * 86_400_000).toISOString();
const DAY = KICKOFF.slice(0, 10);
const later = (days) => new Date(Date.parse(KICKOFF) + days * 86_400_000).toISOString().slice(0, 10);
const HOME = { id: "t_homeA1", name: "Stade Brestois 29" },
  AWAY = { id: "t_awayB2", name: "Olympique de Marseille" };
const form = (over = {}) => ({ match: "m_aaaaa1", date: "2026-12-01", competition: "Ligue 1", venue: "home", opponent: { id: "t_ccccc1", name: "OGC Nice" }, for: 2, against: 1, result: "win", xgFor: 1.4, xgAgainst: 0.8, ...over });
const side = (name) => ({
  table: { place: 9, deserved: 3, expectedPoints: 23.7, clubs: 18, points: 21, played: 14 },
  form: [form(), form({ match: "m_aaaaa2", xgFor: undefined, xgAgainst: undefined, result: "loss", for: 0 })],
  shots: { matches: [{ match: "m_aaaaa1", date: "2026-12-01", opponent: "OGC Nice" }], perMatch: 15.2, goals: 6, xg: 7.6, xgPerShot: 0.1, inBox: 66, against: {}, taken: [[0.9, 0.5, 0.35, 1, 0, 0], [0.8, 0.4, 0.05, 0, 0, 0]], players: [name] },
  players: [
    { id: "p_aaaaa1", name, line: "forward", matches: 14, minutes: 1200, goals: 6, assists: 2, grade: 55, toScore: 22, toAssist: 12, reason: "scorer" },
    { id: "p_aaaaa2", name: `${name} bis`, line: "midfielder", matches: 14, minutes: 1200, goals: 0, assists: 2, grade: 57, toScore: null, toAssist: null, reason: "rated" },
  ],
});
const content = (over = {}) => ({
  version: 1,
  match: { id: "m_next01", date: DAY, kickoff: KICKOFF, season: "2026/2027", stadium: "Stade Francis-Le Blé", competition: { id: "l_3FJFUl", name: "Ligue 1" }, home: HOME, away: AWAY },
  chances: { home: 34, draw: 26, away: 40 },
  sides: { home: side("Ajorque"), away: side("Gouiri") },
  meetings: { played: 10, home: 4, draws: 1, away: 5, last: [{ match: "m_met001", date: "2026-02-20", competition: "Coupe de France", homeId: HOME.id, homeName: HOME.name, awayName: AWAY.name, home: 1, away: 1, homePenalties: 4, awayPenalties: 2 }] },
  words: { title: "Le titre d’Agon", lead: "Sa première phrase.", form: { title: "Marseille ne perd plus", text: "Six matchs." } },
  ...over,
});

const out = (id, over = {}) => ({ player: { id, name: `Joueur ${id}` }, kind: "injury", label: "Hip injury", start: "2026-09-25", expectedReturn: null, matchesMissed: 3, matchesRemaining: null, competition: null, ...over });
const td = (key, values) => dossierTexts.fill(detailsFr[key] ?? key, values ?? {});
/** The read API, by path; an unnamed path answers 500. */
const api = (answers, asked = []) => async (url) => {
  const { pathname } = new URL(url);
  asked.push(pathname);
  return pathname in answers ? Response.json({ data: answers[pathname] }) : new Response("", { status: 500 });
};
const now = (answers, over, asked) => dossierNow(content(over), { lang: "fr", td, fetch: api(answers, asked) });
const HOME_LIST = `/api/teams/${HOME.id}/absences`,
  AWAY_LIST = `/api/teams/${AWAY.id}/absences`,
  THE_MATCH = "/api/matches/m_next01";

test("P2 a dossier that does not exist is not a failure, and a failure is not a dossier that does not exist", async () => {
  const origin = "https://assistant.example.test";
  const asked = [];
  const answer = (status, body) => async (url, options) => {
    asked.push([url, options.next.revalidate]);
    return Response.json(body ?? {}, { status });
  };
  assert.deepEqual(await readDossier(ID, { origin, fetch: answer(200, { ok: true, data: { id: ID } }) }), { id: ID });
  assert.deepEqual(asked, [[`${origin}/assistant/dossiers/${ID}`, 86_400]]);
  assert.equal(await readDossier(ID, { origin, fetch: answer(404) }), null);
  await assert.rejects(readDossier(ID, { origin, fetch: answer(503) }), /503/);
  asked.length = 0;
  for (const id of ["x", "../ask", `${ID}/x`, ID.toUpperCase()]) assert.equal(await readDossier(id, { origin, fetch: answer(200) }), null, id);
  assert.deepEqual(asked, []);
});

test("P3 the absent players, before the match", async () => {
  const other = { id: "l_other1", code: "CL", name: "Champions League" };
  const { absent, score, day } = await now({
    [THE_MATCH]: { status: "not_started" },
    [HOME_LIST]: {
      asOf: "2026-12-03",
      absences: [
        out("p_hip001", { expectedReturn: later(2) }),
        out("p_back01", { expectedReturn: later(-1) }),
        out("p_susp01", { kind: "suspension", label: "Red card suspension", matchesRemaining: 3, expectedReturn: later(16) }),
        out("p_susp01", { expectedReturn: later(5) }),
        out("p_susp02", { kind: "suspension", matchesRemaining: 1, competition: other }),
        out("p_susp03", { kind: "suspension", matchesRemaining: 0 }),
      ],
    },
  });
  assert.deepEqual(absent.home.map((row) => row.id), ["p_susp01", "p_hip001"]);
  const [suspended, hurt] = absent.home;
  assert.ok(suspended.isSuspension && suspended.isUnplaced && suspended.left === 3);
  assert.equal(hurt.reason, "Blessure à la hanche");
  assert.equal(hurt.back, later(2));
  // The other club's list failed: unread, not empty.
  assert.equal(absent.away, null);
  assert.equal(score, null);
  assert.equal(day, new Date().toISOString().slice(0, 10));
});

test("P3 P4 once kicked off, the match's own list; the score once it is over", async () => {
  const lists = { [HOME_LIST]: { absences: [out("p_today1")] }, [AWAY_LIST]: { absences: [] }, [`${THE_MATCH}/absences`]: { home: { absences: [out("p_then01")] }, away: { absences: [] } } };
  const playing = await now({ ...lists, [THE_MATCH]: { status: "in_play", score_home: 1, score_away: 0 } });
  assert.equal(playing.score, null);
  assert.deepEqual(playing.absent.home.map((row) => row.id), ["p_then01"]);
  assert.deepEqual(playing.absent.away, []);
  assert.equal(playing.day, DAY);
  const over = await now({ ...lists, [THE_MATCH]: { status: "finished", score_home: 0, score_away: 2 } });
  assert.deepEqual(over.score, { home: 0, away: 2 });
  assert.equal((await now({ ...lists, [THE_MATCH]: { status: "finished", score_home: null, score_away: null } })).score, null);
  // Put off: its players of today still count.
  assert.deepEqual((await now({ ...lists, [THE_MATCH]: { status: "postponed" } })).absent.home.map((row) => row.id), ["p_today1"]);
});

const plain = (tag) => ({ children, ...rest }) => React.createElement(tag, rest.lang ? { lang: rest.lang } : null, children);
async function pageOf(dossier, live) {
  const Name = ({ club, player }) => React.createElement("i", { "data-image": (club ?? player).name });
  const page = await compile("views/DossierPage.jsx", {
    "next/link": { __esModule: true, default: ({ href, children, title }) => React.createElement("a", { href, title }, children) },
    "../components/DossierLive.jsx": { ClubCrest: Name, PlayerAvatar: Name, DossierFrame: plain("article"), Kickoff: ({ date }) => date, ShareDossier: ({ share }) => share },
    "../components/LegalShell.jsx": { __esModule: true, default: plain("main") },
    "../i18n/config.js": i18nConfig,
    "../i18n/french-usage.js": frenchUsage,
    "../i18n/details-server.js": { loadServerDetails: async () => detailsFr },
    "../i18n/dossier-server.js": dossierTexts,
    "../server/dossier.js": { dossierNow: async () => live },
    "../server/share-image-address.js": shareAddress,
    "../services/assistant-path.js": assistantPath,
    "../services/club-names.js": clubNames,
  });
  return { html: renderToStaticMarkup(await page.default({ dossier, lang: "en" })), page };
}
const dossier = (over, lang = "fr") => ({ id: ID, match: "m_next01", lang, madeAt: "2026-12-31T20:40:00Z", content: content(over) });
const LIVE = { score: null, day: "2026-12-31", absent: { home: null, away: [] } };

test("P5 the page draws the whole dossier", async () => {
  const live = { score: { home: 0, away: 2 }, day: DAY, absent: { home: [{ id: "p_susp01", name: "Mboup", reason: "Suspension", isSuspension: true, isUnplaced: true, left: 3 }], away: [] } };
  const { html, page } = await pageOf(dossier(), live);
  assert.match(html, /<main lang="en"><article lang="fr">/);
  for (const text of ["Le titre d’Agon", "Sa première phrase.", "Marseille ne perd plus", "34 %", "Brest gagne", "15,2", "0,10", "Ajorque", "22 %", "57", "Suspension", "Matchs à purger : 3", "compétition non précisée", "Aucun absent connu", "victoires de Marseille", "Coupe de France · 4–2 aux tirs au but", "Score final", "31 décembre 2026"])
    assert.ok(html.replaceAll(/[\u00a0\u202f]/g, " ").includes(text), text);
  assert.ok(html.includes('href="/matchs?id=m_next01"'));
  // On a phone the bar at the top has room for the two clubs, not for the story.
  assert.match(html, /<h1 data-phone-title="Brest – Marseille">/);
  const { html: told } = await pageOf(dossier({ words: { title: "Brest : 34 % ?", lead: "« Oui » à 34 %." } }), live);
  assert.ok(told.includes("Brest\u00a0: 34\u00a0%\u00a0?") && told.includes("«\u00a0Oui\u00a0» à 34\u00a0%."));
  assert.ok(!/undefined|NaN|\[object|\{\w+\}/.test(html));
  const meta = page.dossierMetadata(dossier());
  assert.equal(meta.title, "Brest – Marseille : le dossier du match");
  assert.equal(meta.robots.index, false);
  assert.equal(meta.alternates.canonical, `/dossiers/${ID}`);
});

test("P8 each club's own count of matches, and the first of a month as French writes it", async () => {
  const spaced = ({ html }) => html.replaceAll(/[\u00a0\u202f]/g, " ");
  const two = side("Gouiri");
  two.shots.matches = [...two.shots.matches, { match: "m_aaaaa2", date: "2026-12-08", opponent: "OGC Nice" }];
  const live = { ...LIVE, day: "2027-01-01", absent: { home: [{ id: "p_back01", name: "Mboup", reason: "Blessure", back: "2027-02-01" }], away: [] } };
  const madeOn = (day, lang) => ({ ...dossier({ sides: { home: side("Ajorque"), away: two } }, lang), madeAt: `${day}T08:00:00Z` });
  const french = spaced(await pageOf(madeOn("2027-01-01", "fr"), live));
  for (const text of ["Derniers matchs mesurés : Brest 1, Marseille 2", "Écrit par Agon le 1er janvier 2027", "Liste du 1er janvier 2027", "1er févr."]) assert.ok(french.includes(text), text);
  assert.ok(spaced(await pageOf(dossier(), LIVE)).includes("Derniers matchs mesurés : 1<"));
  assert.ok(spaced(await pageOf(madeOn("2027-01-11", "fr"), live)).includes("le 11 janvier 2027"));
  assert.ok(!spaced(await pageOf(madeOn("2027-01-01", "de"), live)).includes("1er"));
  for (const [name, text] of [["Association Jeunesse Auxerroise", "victoires d’Auxerre"], ["Le Havre AC", "victoires du Havre"], ["Paris Saint-Germain FC", "victoires du Paris Saint-Germain"]])
    assert.ok(spaced(await pageOf(dossier({ match: { ...content().match, away: { id: "t_ddddd1", name } } }), LIVE)).includes(text), text);
  assert.ok(spaced(await pageOf(dossier({ words: { title: "Il n'a encaissé qu'un but", lead: null } }), LIVE)).includes("Il n’a encaissé qu’un but"));
});

test("P5 the page holds without what a dossier lacks", async () => {
  const bare = { table: null, form: [], shots: null, players: [] };
  const words = { title: "Le titre", lead: "La phrase." };
  const { html } = await pageOf(dossier({ chances: null, meetings: null, sides: { home: bare, away: bare }, words }), LIVE);
  for (const text of ["Pronostic", "Forme", "Tirs", "Joueurs clés", "Face-à-face", "Score final"]) assert.ok(!html.includes(text), text);
  assert.ok(html.includes("Liste indisponible") && html.includes("Aucun absent connu"));
  // One club alone has figures: a promoted club, a side from a league whose shots are not measured.
  const half = await pageOf(dossier({ sides: { home: bare, away: side("Gouiri") }, words: { title: "Le titre", lead: null } }, "ru"), LIVE);
  assert.ok(half.html.includes("Gouiri"));
  for (const page of [html, half.html]) assert.ok(!/undefined|NaN|\[object|\{\w+\}/.test(page));
});

test("P6 the texts, in every language", () => {
  const flat = (value, at = "") => (typeof value === "string" ? [[at, value]] : Object.entries(value).flatMap(([key, v]) => flat(v, `${at}.${key}`)));
  const holes = (text) => [...text.matchAll(/\{\w+\}/g)].map(([hole]) => hole).sort().join();
  const reference = new Map(flat(dossierTexts.dossierCopy("fr")));
  for (const lang of i18nConfig.SUPPORTED_LANGUAGES) {
    const texts = flat(dossierTexts.dossierCopy(lang));
    assert.deepEqual(texts.map(([key]) => key), [...reference.keys()], lang);
    for (const [key, value] of texts) assert.equal(holes(value), holes(reference.get(key)), `${lang} ${key}`);
    if (lang !== "fr") assert.notEqual(dossierTexts.dossierCopy(lang).note, reference.get(".note"), lang);
  }
});

test("P7 in the conversation, the dossier's link is a card", async () => {
  const { default: Answer } = await compile("components/AssistantAnswer.jsx", {
    "next/link": { __esModule: true, default: ({ href, children }) => React.createElement("a", { href }, children) },
    "../services/assistant-path.js": assistantPath,
    "../services/assistant-text.js": assistantText,
  });
  const draw = (text) => renderToStaticMarkup(React.createElement(Answer, { text }));
  const link = `[Dossier Brest – Marseille](/dossiers/${ID})`;
  assert.match(draw(`Marseille est favori.\n\n${link}`), /<p>Marseille est favori\.<\/p><p data-dossier=""><a href="\/dossiers\//);
  for (const text of [`Voir ${link}.`, "[Marseille](/clubs?id=t_2s2eyG)", `[x](/dossiers/${ID}/x)`]) assert.ok(!draw(text).includes("data-dossier"), text);
});
