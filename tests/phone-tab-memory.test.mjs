// The page a phone's tab reopens (GH #422): never one of the footer's, the sign-in nor a missing page.
import test from "node:test";
import assert from "node:assert/strict";
import {
  chooseTab,
  isTabPlace,
  lastPage,
  visit,
} from "../dashboard/frontend/src/services/tab-memory.js";

const store = new Map();
globalThis.window = {
  sessionStorage: {
    getItem: (key) => store.get(key) ?? null,
    setItem: (key, value) => store.set(key, value),
  },
};
const show = (url, section, options = {}) =>
  visit({
    lang: "fr",
    url,
    section,
    root: false,
    traversed: false,
    kept: isTabPlace(url.split("?")[0], section),
    ...options,
  });

test("a page of the footer is shown in its tab and never reopened by it", () => {
  store.clear();
  assert.equal(show("/", "overview", { root: true }), "overview");
  for (const url of ["/offres/", "/wiki/", "/confidentialite/", "/connexion/", "/nimporte-quoi"]) {
    assert.equal(show(url, ""), "overview", url);
    assert.equal(lastPage("fr", "overview"), "/", url);
  }
  // Opened straight from outside, a missing page leaves the home tab at its root.
  store.clear();
  assert.equal(show("/nimporte-quoi", "", { external: true }), "overview");
  assert.ok(!lastPage("fr", "overview"));
});

test("a match, the account and a report are still found where they were left", () => {
  store.clear();
  show("/", "overview", { root: true });
  assert.equal(show("/matchs/?id=m_1", "calendar"), "overview");
  assert.equal(lastPage("fr", "overview"), "/matchs/?id=m_1");
  show("/compte/", "");
  assert.equal(lastPage("fr", "overview"), "/compte/");
  chooseTab("fr", "players");
  show("/joueurs/", "players", { root: true });
  show("/rapport/?id=m_1", "");
  assert.equal(lastPage("fr", "players"), "/rapport/?id=m_1");
  assert.equal(lastPage("fr", "overview"), "/compte/");
});

test("each language keeps the tab and the page that opened a detail", () => {
  store.clear();
  show("/joueurs/", "players", { root: true });
  show("/matchs/?id=m_1", "calendar", { entryKey: "fromPlayers" });
  show("/en/clubs/", "teams", { lang: "en", root: true });
  show("/en/matchs/?id=m_2", "calendar", { lang: "en", entryKey: "fromTeams" });
  assert.equal(lastPage("fr", "players"), "/matchs/?id=m_1");
  assert.equal(lastPage("en", "teams"), "/en/matchs/?id=m_2");
  assert.equal(lastPage("en", "players"), "");
  chooseTab("fr", "teams");
  assert.equal(show("/matchs/?id=m_1", "calendar", { entryKey: "fromPlayers", traversed: true }), "players");
  assert.equal(lastPage("en", "teams"), "/en/matchs/?id=m_2");
  assert.deepEqual([...store.keys()], ["vega:tabs"]);
});

test("a saved single language survives the first visit in another language", () => {
  store.clear();
  store.set("vega:tabs", JSON.stringify({ lang: "fr", active: "calendar", last: { calendar: "/matchs/" }, owners: [] }));
  chooseTab("en", "players");
  assert.equal(lastPage("fr", "calendar"), "/matchs/");
  assert.equal(show("/joueurs/?id=p_1", "players"), "calendar");
  assert.equal(show("/en/clubs/?id=t_1", "teams", { lang: "en" }), "players");
});
