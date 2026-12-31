// What an alert's rule finds on the read API (src/alert-watch.mjs), and the e-mail that tells it (src/alert-mails.mjs), on
// answers of the API's own shape. Failure modes: FAILURE_MODES.md, section 22.
import { test } from "node:test";
import assert from "node:assert/strict";
import { ReadRefusal } from "../../assistant/src/tools/api.mjs";
import { writeAlertMail } from "../src/alert-mails.mjs";
import { STATS } from "../src/alert-rules.mjs";
import { ALERT_MAILS } from "../src/alert-texts.mjs";
import { ageOn, createBirths, findsOf } from "../src/alert-watch.mjs";
import { LANGUAGES } from "../src/billing-texts.mjs";

const LIGUE_2 = { id: "l_0275VP", name: "Ligue 2" }, MLS = { id: "l_MLS001", name: "MLS" };
const CATALOGUE = {
  defaultSeason: "2026/2027",
  seasons: [
    { id: "2025/2026", chunks: [{ leagueId: MLS.id, meta: { startDate: "2026-02-21" } }, { leagueId: LIGUE_2.id, meta: { startDate: "2025-08-09" } }] },
    // The next year of MLS is listed before its first match.
    { id: "2026/2027", chunks: [{ leagueId: LIGUE_2.id, meta: { startDate: "2026-08-08" } }, { leagueId: MLS.id, meta: { startDate: "2027-02-20" } }] },
  ],
};
/** A read API: `answers` by path, a function of its parameters or a value; `asked`: what was read. */
function world(answers, today = "2026-12-31") {
  const asked = [];
  const read = async (path, params = {}) => {
    asked.push([path, params]);
    const answer = answers[path];
    if (answer === undefined) throw new ReadRefusal("not_found");
    return { data: typeof answer === "function" ? answer(params) : answer };
  };
  return { asked, context: { read, catalogue: async () => CATALOGUE, today, birthOf: createBirths() } };
}
const riser = (n, more = {}) => ({ id: `p_aaaaa${n}`, name: `Joueur ${n}`, team: { id: "t_aaaaa1", name: "Club" }, position: "Avant-centre", grade_before: 48, grade_last: 58, delta: 10, injury_return: false, image_url: "https://cdn.pitchapi.dev/images/players/1.webp", grades: [40, 50, 45, 55, 50, 58, 60, 55, 57, 60], ...more });
const born = (n, birth_date) => ({ [`/api/players/p_aaaaa${n}`]: { birth_date } });
const names = ({ finds }) => finds.map(({ detail }) => detail.name);

test("an age is counted in whole years, on the day", () => {
  assert.deepEqual([ageOn("2004-12-31", "2026-12-31"), ageOn("2005-01-01", "2026-12-31"), ageOn("2004-02-29", "2026-02-28")], [22, 21, 21]);
});

test("L8: who rises: high enough, by enough, not back from an injury, of the age and the line asked", async () => {
  const up = [riser(1), riser(2), riser(3, { grade_last: 54.9 }), riser(4, { delta: 4.9 }), riser(5, { injury_return: true }), riser(6, { position: "Défenseur central" }), riser(7)];
  const { asked, context } = world({ "/api/player-form": { up }, ...born(1, "2005-03-01"), ...born(2, "1999-03-01"), ...born(6, "2006-03-01"), ...born(7, null) });
  const out = await findsOf({ kind: "rise", leagues: [LIGUE_2], ageMax: 22 }, context);
  assert.deepEqual(names(out), ["Joueur 1", "Joueur 6"]);
  assert.deepEqual(out.finds[0], {
    mark: "p_aaaaa1:2026/2027",
    // What the e-mail shows of him: his photo, his club's crest and his ten grades.
    detail: { id: "p_aaaaa1", name: "Joueur 1", team: "Club", before: 48, last: 58, photo: up[0].image_url, club: "t_aaaaa1", league: LIGUE_2.id, lastTen: up[0].grades, age: 21 },
  });
  // L9: nobody of unknown age passes for a youngster; they are named apart.
  assert.deepEqual(out.undated, ["Joueur 7"]);
  assert.deepEqual(names(await findsOf({ kind: "rise", leagues: [LIGUE_2], line: "D" }, context)), ["Joueur 6"]);
  // Without an age asked, one that is not known is no reason to leave anybody out.
  assert.deepEqual(names(await findsOf({ kind: "rise", leagues: [LIGUE_2] }, context)), ["Joueur 1", "Joueur 2", "Joueur 6", "Joueur 7"]);
  // A birth date does not change: read once. One not known is asked again.
  assert.equal(asked.filter(([path]) => path === "/api/players/p_aaaaa1").length, 1);
  assert.equal(asked.filter(([path]) => path === "/api/players/p_aaaaa7").length, 2);
});

test("L10: a league that follows the calendar year is read in the season it is in", async () => {
  const { asked, context } = world({ "/api/player-form": { minutes: [{ ...riser(1), minutes_before: 40, minutes_last: 300, delta: 260 }, { ...riser(2), minutes_before: 200, minutes_last: 300, delta: 100 }] }, ...born(1, "2005-03-01") });
  const out = await findsOf({ kind: "starter", leagues: [LIGUE_2, MLS] }, context);
  assert.deepEqual(asked.filter(([path]) => path === "/api/player-form").map(([, { season, leagues }]) => [leagues, season]), [[LIGUE_2.id, "2026/2027"], [MLS.id, "2025/2026"]]);
  // The same player in two competitions is one find.
  assert.deepEqual(out.finds.map(({ detail }) => [detail.name, detail.before, detail.last]), [["Joueur 1", 40, 300]]);
});

test("a season's figure: who reaches it, over the competitions together, and whether that is everybody", async () => {
  const rows = (n, goals) => Array.from({ length: n }, (_, i) => ({ id: `p_${String(i).padStart(6, "0")}`, name: `J${i}`, team: "Club · Autre", position: "Avant-centre", goals }));
  const { asked, context } = world({ "/api/read/players": ({ limit }) => ({ players: [...rows(2, 10), { ...rows(3, 9)[2] }].slice(0, limit) }) });
  const out = await findsOf({ kind: "stat", stat: "goals", min: 10, leagues: [LIGUE_2], minutes: 450, line: "A" }, context);
  assert.deepEqual([names(out), out.isWhole, out.finds[0].detail.value, out.finds[0].detail.team], [["J0", "J1"], true, 10, "Club"]);
  const [, params] = asked.find(([path]) => path === "/api/read/players");
  assert.deepEqual([params.sort, params.pos, params.minTotalMinutes, params.leagues], ["goals", "A", 450, LIGUE_2.id]);
  const wide = world({ "/api/read/players": ({ limit }) => ({ players: rows(limit, 10) }) });
  assert.equal((await findsOf({ kind: "stat", stat: "goals", min: 1 }, wide.context)).isWhole, false);
});

test("L11: a player's matches: played, finished, of the last days, once their figures are there", async () => {
  const day = (id, date, more = {}, status = "finished") => ({ match: { id, status, home: { name: "A", score: 2 }, away: { name: "B", score: 1 } }, row: { matchId: id, date, minutes: 90, goals: 0, assists: 0, grade: 61.23, ...more } });
  const all = [day("m_aaaaa1", "2026-12-28", { goals: 1 }), day("m_aaaaa2", "2026-12-20", { goals: 2 }), day("m_aaaaa3", "2026-12-31", { grade: null, assists: 1 }), day("m_aaaaa4", "2026-12-30", { grade: null }), day("m_aaaaa5", "2026-12-29", { minutes: 0 }), day("m_aaaaa6", "2026-12-31", { goals: 1 }, "in_play")];
  const season = { fixtures: all.map(({ match }) => ({ id: match.id })), matches: all.map(({ match }) => match), appearances: all.map(({ row }) => row), teams: [], competitions: [] };
  const { context } = world({ "/api/read/player": season });
  const player = { id: "p_aaaaa1", name: "Élie Durand" };
  const found = async (on) => (await findsOf({ kind: "player", player, on }, context)).finds.map(({ mark }) => mark.split(":")[1]);
  // The third waits for its grade: a day is left for it. The fourth had its day.
  assert.deepEqual(await found("match"), ["m_aaaaa1", "m_aaaaa4"]);
  assert.deepEqual(await found("goal"), ["m_aaaaa1"]);
  assert.deepEqual(await found("involved"), ["m_aaaaa1", "m_aaaaa3"]);
  const [{ detail }] = (await findsOf({ kind: "player", player, on: "goal" }, context)).finds;
  assert.deepEqual(detail, { id: "p_aaaaa1", name: "Élie Durand", match: "m_aaaaa1", date: "2026-12-28", score: "A 2-1 B", minutes: 90, goals: 1, assists: 0, grade: 61.2, lastTen: [61.2, 61.2] });
  // Nobody of this name has played this season: nothing, and no fault.
  assert.deepEqual((await findsOf({ kind: "player", player, on: "goal" }, world({}).context)).finds, []);
});

const RISE = { alertId: "a", title: "Un jeune <explose>", kind: "rise" };
const rises = (n) => Array.from({ length: n }, (_, i) => ({ ...RISE, mark: `m${i}`, detail: { id: `p_aaaaa${i}`, name: `Joueur ${i}`, team: "Club", before: 48, last: 58, age: 21 } }));
const PLACES = { site: "https://app.agonetic.com", contact: "hello@agonetic.com" };

test("the e-mail: the names first, each a link to its page, what the figure is, where to stop it", () => {
  const one = writeAlertMail({ lang: "fr", finds: rises(1) }, PLACES);
  assert.equal(one.subject, "Alerte Agon : Joueur 0");
  for (const text of ["21 ans · Club", "58,0", "48,0", "cinq matchs d", "https://app.agonetic.com/joueurs/?id=p_aaaaa0", "https://beta.agonetic.com/compte#assistants", "merci de ne pas y répondre"]) {
    assert.ok(one.html.includes(text), text);
    assert.ok(one.text.includes(text), text);
  }
  assert.ok(one.html.includes("Un jeune &lt;explose&gt;") && !one.html.includes("<explose>"));
  const many = writeAlertMail({ lang: "fr", finds: [...rises(20), { alertId: "b", title: "Ses matchs", kind: "player", mark: "x", detail: { id: "p_aaaaa1", name: "Joueur 1", match: "m_aaaaa1", date: "2026-12-28", score: "A 2-1 B", minutes: 90, goals: 1, assists: 0 } }] }, PLACES);
  assert.equal(many.subject, "Alerte Agon : Joueur 0, Joueur 1, Joueur 2 +17");
  assert.ok(many.text.includes("Ses matchs") && many.text.includes("\n\n+4\n\n") && many.text.includes("A 2-1 B · 28 décembre · 90 min · Buts : 1"));
  // No grade came: no figure, so nothing says what it is.
  assert.doesNotMatch(many.text, /sur 100/);
});

const FILES = ["a", "b"].map((letter) => `${letter.repeat(64)}.webp`);
const TEN = [40, 50, 60, 30, 50, 60, 70, 55, 45, 60];
const DRAWN = { photo: FILES[0], crest: FILES[1], bars: TEN, lit: 5, isDrawn: true, colour: "#093877", changes: [{ key: "duels", unit: "percent", before: 41, last: 55 }] };

test("L19: the e-mail opens on one player: his picture, his two halves, what changed; the others come under him", () => {
  const [low, high] = rises(2);
  high.detail.last = 70;
  const { subject, html, text } = writeAlertMail({ lang: "fr", finds: [low, high], story: DRAWN }, PLACES);
  assert.equal(subject, "Alerte Agon : Joueur 1, Joueur 0");
  const picture = `https://app.agonetic.com/api/alert-image?photo=${FILES[0]}&amp;crest=${FILES[1]}&amp;bars=40-50-60-30-50-60-70-55-45-60&amp;lit=5`;
  for (const part of [`src="${picture}"`, `src="https://app.agonetic.com/api/alert-image?crest=${FILES[1]}"`, "#093877", "48,0", "70,0", "Chaque colonne est un match", "Dans la même alerte"]) assert.ok(html.includes(part), part);
  assert.match(text, /Joueur 1 gagne maintenant 55\s% de ses duels, contre 41\s% avant\./);
  assert.ok(html.indexOf("Joueur 0", html.indexOf("Dans la même alerte")) > 0 && !html.slice(html.indexOf("Dans la même alerte")).includes(">Joueur 1<"));
});

test("L20: without its picture the e-mail says the same, and nothing of columns that are not there", () => {
  for (const story of [undefined, {}, { ...DRAWN, isDrawn: false }]) {
    const { html } = writeAlertMail({ lang: "fr", finds: rises(1), story }, PLACES);
    assert.ok(html.includes("58,0") && html.includes("Voir sa fiche"));
    assert.doesNotMatch(html, /alert-image|Chaque colonne|undefined|null/);
  }
});

test("L12: every language says everything, with the site's own words for the statistics", async () => {
  assert.deepEqual(Object.keys(ALERT_MAILS).sort(), [...LANGUAGES].sort());
  const fields = Object.keys(ALERT_MAILS.fr);
  for (const [lang, copy] of Object.entries(ALERT_MAILS)) {
    assert.deepEqual(Object.keys(copy), fields, lang);
    assert.deepEqual(Object.keys(copy.stats), STATS, lang);
    const { default: site } = await import(`../../../dashboard/frontend/src/i18n/messages-core/${lang}.js`);
    for (const stat of STATS.filter((key) => key !== "grade")) assert.equal(copy.stats[stat], site[`metrics.${stat}`], `${lang} ${stat}`);
    const match = { id: "p_aaaaa1", name: "J", match: "m_aaaaa1", date: "2026-12-28", score: "A 2-1 B", minutes: 90, goals: 1, assists: 1, grade: 61.2 };
    for (const finds of [rises(2), [{ ...rises(1)[0], kind: "starter" }], [{ ...rises(1)[0], kind: "stat", stat: "goals", detail: { id: "p_aaaaa1", name: "J", value: 10 } }], [{ ...rises(1)[0], kind: "player", detail: match }]])
      for (const key of Object.keys(ALERT_MAILS.fr.changes)) {
        const story = { ...DRAWN, changes: [{ key, unit: key === "duels" ? "percent" : "count", before: 2, last: 7 }] };
        const { subject, text, html } = writeAlertMail({ lang, finds, story }, PLACES);
        assert.doesNotMatch(subject + text + html, /\{\w+\}|undefined|NaN|null/, lang);
      }
    assert.deepEqual(Object.keys(copy.changes), Object.keys(ALERT_MAILS.fr.changes), lang);
  }
});
