// Cross-package parity test (MC-04): verifies that the frontend user-preferences
// contract (dashboard/frontend/src/services/user-preferences.js) and the backend
// Account API validator (backend/account/src/contract.mjs) share the exact same
// CONTRACT_VERSION, round-trip defaults/themes/max-bound payloads, and reject
// malformed documents identically.
import test from "node:test";
import assert from "node:assert/strict";
import { parsePlayerRead } from "../backend/api/src/routes/players.mjs";
import {
  CONTRACT_VERSION as SITE_CONTRACT_VERSION,
  LIMITS,
  fromContract,
  toContract,
  validateContract,
} from "../dashboard/frontend/src/services/user-preferences.js";
import {
  EMPTY_RESEARCH,
  cleanResearch,
} from "../dashboard/frontend/src/services/research-storage.js";
import {
  ContractError,
  MAX_DOCUMENT_BYTES,
  checkContract,
} from "../backend/account/src/contract.mjs";

const entry = (kind, id, extra = {}) => ({
  kind,
  id,
  name: id,
  season: "",
  imageUrl: "",
  ...(kind === "players"
    ? {
        scope: {
          league: "all",
          focus: "all",
          role: "all",
          venue: "all",
          result: "all",
          from: "",
          to: "",
        },
      }
    : {}),
  ...extra,
});

test("a saved player search retains filters when encoding the commas grows the URL", () => {
  const ids = Array.from({ length: 200 }, (_, i) =>
    i < 124 ? "l_v" + String(i + 1).padStart(7, "0") : "l_" + String(i + 1).padStart(6, "0"),
  );
  const query = "?season=2026/2027&leagues=" + ids.join(",") + "&q=" + encodeURIComponent("马".repeat(100))
    + "&gmin=50." + "0".repeat(330) + "&smin=50." + "0".repeat(300) + "&minTotalMinutes=900";
  const original = parsePlayerRead(new URLSearchParams(query));
  assert.equal(original.scope.leagueIds.length, ids.length);
  assert.equal(original.minTotalMinutes, 900);
  const sent = validateContract({ v: 1, views: [{ id: "one", query }] });
  assert.ok(query.length < 4000 && sent.views[0].query.length > 4000);
  const restored = fromContract(JSON.parse(checkContract(sent)));
  const saved = restored.research.views[0].query;
  assert.equal(new URLSearchParams(saved).get("minTotalMinutes"), "900");
  assert.deepEqual(parsePlayerRead(new URLSearchParams(saved)), original);
  assert.equal(saved, sent.views[0].query);
});

test("MC-04b: default, populated, and 'system' theme contracts pass checkContract and round-trip losslessly", () => {
  for (const theme of ["light", "dark", "system", null]) {
    const doc = toContract({
      preferences: {},
      research: EMPTY_RESEARCH,
      theme,
      language: "fr",
      competition: null,
    });
    assert.equal(doc.v, 1);
    const parsed = JSON.parse(checkContract(doc));
    assert.deepEqual(validateContract(parsed), doc);
    assert.equal(fromContract(parsed).theme, theme);
  }

  const populated = toContract({
    preferences: {
      focus: "all",
      defaultSeason: "2026/2027",
      favoriteLeagueIds: ["l_3FJFUl", "l_4WFCIZ"],
      onboardingComplete: true,
      homeCountry: "none",
      homePriority: "location",
    },
    research: cleanResearch({
      version: 1,
      activeList: "scouting",
      lists: [
        {
          id: "main",
          name: "Ma sélection",
          entries: [
            entry("clubs", "t_aaaaa1"),
            entry("players", "p_aaaab1", { replaces: true, season: "2026/2027" }),
          ],
        },
        {
          id: "scouting",
          name: "Pistes ⭐",
          entries: [entry("nations", "t_bbbbb1"), entry("matches", "m_ccccc1")],
        },
      ],
      views: [{ id: "v1", name: "Ailiers", query: "pos=F&minutes=900" }],
      templates: [
        {
          id: "t1",
          name: "Mon indice",
          groups: ["F"],
          minMinutes: 600,
          weights: [{ key: "xg", direction: "max", weight: 2 }],
        },
      ],
      comparison: [entry("players", "p_aaaab1", { season: "2026/2027" })],
      settings: { columns: ["matches", "xg"] },
    }),
    theme: "system",
    language: "en",
    competition: "l_3FJFUl",
  });

  const serialized = checkContract(populated);
  const roundTripped = validateContract(JSON.parse(serialized));
  assert.deepEqual(roundTripped, populated);
  assert.equal(roundTripped.theme, "system");
  assert.equal(roundTripped.country, "none");
  assert.equal(roundTripped.homePriority, "location");
});

test("a null setting defaults locally without clearing lists, views or comparisons", () => {
  const saved = toContract({
    research: {
      lists: [{ id: "main", name: "Scouting", entries: [entry("clubs", "t_aaaaa1")] }],
      views: [{ id: "v1", name: "Stars", query: "minutes=900" }, { id: "v2", name: "Youth", query: "age=20" }],
      comparison: [entry("players", "p_aaaab1", { season: "2026/2027" })],
    },
  });
  assert.equal(saved.lists[0].entries[0].id, "t_aaaaa1");
  assert.equal(saved.views.length, 2);
  assert.equal(saved.comparison.length, 1);
  for (const change of [
    (doc) => { doc.researchSettings = null; },
    (doc) => { doc.views[1].settings = null; },
    (doc) => { doc.comparison[0].scope = null; },
  ]) {
    const raw = structuredClone(saved);
    change(raw);
    const restored = validateContract(JSON.parse(checkContract(raw)));
    assert.deepEqual(restored.lists, saved.lists);
    assert.deepEqual(restored.views, saved.views);
    assert.deepEqual(restored.comparison, saved.comparison);
    assert.deepEqual(restored.researchSettings, saved.researchSettings);
  }
});

test("MC-04c: maximum-bound site contract stays accepted by backend checkContract within MAX_DOCUMENT_BYTES", () => {
  const many = (n, fn) => Array.from({ length: n }, (_, i) => fn(i));
  const maxDoc = validateContract({
    v: SITE_CONTRACT_VERSION,
    focus: "all",
    theme: "system",
    leagues: many(LIMITS.leagues, (i) => `l_x${i}`),
    lists: many(LIMITS.lists, (i) => ({
      id: `list_${i}`,
      name: `List ${i}`,
      entries: i === 0 ? many(LIMITS.entries, (j) => entry("clubs", `t_c${j}`)) : [],
    })),
    views: many(LIMITS.views, (i) => ({ id: `v_${i}`, name: `View ${i}`, query: "pos=F" })),
    templates: many(LIMITS.templates, (i) => ({
      id: `t_${i}`,
      name: `Template ${i}`,
      groups: ["F"],
      minMinutes: 300,
      weights: [{ key: "xg", direction: "max", weight: 1 }],
    })),
    comparison: many(LIMITS.comparison, (i) => entry("players", `p_p${i}`, { season: "2026/2027" })),
  });

  assert.equal(maxDoc.leagues.length, LIMITS.leagues);
  assert.equal(maxDoc.lists.length, LIMITS.lists);
  assert.equal(maxDoc.lists[0].entries.length, LIMITS.entries);
  const text = checkContract(maxDoc);
  assert.ok(Buffer.byteLength(text, "utf8") <= MAX_DOCUMENT_BYTES);
  assert.deepEqual(validateContract(JSON.parse(text)), maxDoc);
});

test("MC-04d: invalid versions, non-objects, NUL bytes, and lone surrogates are rejected", () => {
  for (const badVersion of [0, 2, "1", null, undefined]) {
    const payload = { ...toContract(), v: badVersion };
    assert.throws(() => validateContract(payload), /version/i);
    assert.throws(
      () => checkContract(payload),
      (err) => err instanceof ContractError && err.code === "CONTRACT_VERSION",
    );
  }

  for (const nonObject of [null, "text", 123, [], true]) {
    assert.throws(() => validateContract(nonObject));
    assert.throws(
      () => checkContract(nonObject),
      (err) => err instanceof ContractError && err.code === "CONTRACT_INVALID",
    );
  }

  // PostgreSQL jsonb rejects NUL (\u0000) and lone surrogates (\ud800..\udfff).
  const withNul = { ...toContract(), lists: [{ id: "main", name: "Bad\u0000Name", entries: [] }] };
  assert.throws(
    () => checkContract(withNul),
    (err) => err instanceof ContractError && err.code === "CONTRACT_INVALID",
  );
  const withSurrogate = {
    ...toContract(),
    lists: [{ id: "main", name: "Bad\ud800Name", entries: [] }],
  };
  assert.throws(
    () => checkContract(withSurrogate),
    (err) => err instanceof ContractError && err.code === "CONTRACT_INVALID",
  );

  // Valid astral Unicode (surrogate pair) and literal backslash-u text are accepted.
  const validUnicode = {
    ...toContract(),
    lists: [{ id: "main", name: "Équipe ⚽ \\u0000", entries: [] }],
  };
  assert.ok(checkContract(validUnicode));
});

test("a fantasy list name clipped beside an emoji still passes the Account API validator", async () => {
  const { cleanFantasySquad, syncSquadToResearchLists } = await import("../dashboard/frontend/src/services/fantasy-squads.js");
  for (const width of [38, 39, 40]) {
    const prefix = "A".repeat(width);
    const squad = cleanFantasySquad("fpl", {
      teamId: "7", teamName: prefix + "🏆", players: [{ name: "One", vegaPlayerId: "p_1" }],
    });
    const research = syncSquadToResearchLists(EMPTY_RESEARCH, "fpl", squad);
    const doc = toContract({ research });
    assert.doesNotThrow(() => checkContract(doc));
    assert.ok(doc.lists.at(-1).name.endsWith(width === 38 ? "🏆" : prefix));
  }
});
