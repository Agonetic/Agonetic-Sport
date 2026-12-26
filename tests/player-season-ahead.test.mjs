// A player's season asked before his page draws it (docs/audits/2026-12-26/FAILURE_MODES_PLAYER_SEASON.md: the numbers
// in the names).
import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { actorReadKey } from "../dashboard/frontend/src/services/actor-reads.js";
import { heldManifestDetails, manifestReads } from "../dashboard/frontend/src/services/bootstrap-manifest.js";
import { createResourceCache } from "../dashboard/frontend/src/services/resource-cache.js";
import { cachedResource } from "../dashboard/frontend/src/services/resources.js";
import * as navigation from "../dashboard/frontend/src/services/navigation-prefetch.js";
import { compile } from "./support/render-component.mjs";

const { actorIntent } = navigation;
const levels = [];
const { readSeasonAhead, readSeasonBefore, seasonBefore } = await compile("services/player-season-ahead.js", {
  "./club-scout.js": { startEuropeLevels: (asked) => levels.push(asked.season) },
  "./navigation-prefetch.js": navigation,
});

const seasons = ["2026/2027", "2025/2026", "2024/2025"];
const manifest = {
  storage: "aws-relational",
  publicationVersion: "7",
  capabilities: { actorSummary: true, compactReads: { player: true, club: true } },
  seasons: seasons.map((id) => ({ id, chunks: [{ leagueId: "l_3FJFUl" }] })),
};
const f = { season: "2026/2027", manifest };
const tick = () => new Promise((resolve) => setTimeout(resolve, 20));

/** Runs `run` in a page at `href`, and returns the reads asked. */
async function asked(href, run, answer = () => Promise.reject(new Error("down"))) {
  const before = { window: globalThis.window, fetch: globalThis.fetch };
  const reads = [];
  globalThis.window = { location: { href } };
  globalThis.fetch = (url, options) => {
    reads.push(new URL(String(url), "https://vega.example"));
    return answer(url, options);
  };
  try {
    run();
    await tick();
  } finally {
    globalThis.window = before.window;
    globalThis.fetch = before.fetch;
  }
  return reads;
}
const page = (id, more = "") => `https://vega.example/joueurs?id=${id}${more}`;

test("PS1 the season before the one shown, none after the last or for an unknown one", () => {
  assert.equal(seasonBefore(seasons, "2026/2027"), "2025/2026");
  assert.equal(seasonBefore(seasons, "2024/2025"), "");
  assert.equal(seasonBefore(seasons, "1999/2000"), "");
  assert.equal(seasonBefore([], "2026/2027"), "");
});

test("PS2 the season tapped is asked at once, once, under the page's own name", async () => {
  const id = "p_Ab12C1";
  let settle;
  const pending = new Promise((resolve) => (settle = resolve));
  const reads = await asked(
    page(id),
    () => {
      readSeasonAhead(f, id, "2025/2026");
      readSeasonAhead(f, id, "2025/2026");
    },
    () => pending,
  );
  settle(new Response("{}", { status: 503 }));
  assert.equal(reads.length, 1);
  assert.equal(reads[0].searchParams.get("player"), id);
  assert.equal(reads[0].searchParams.get("season"), "2025/2026");
  const own = actorIntent(page(id, "&season=2025%2F2026"), page(id), { ...f, season: "2025/2026" });
  const ahead = actorIntent(page(id, "&season=2025%2F2026"), page(id), f);
  assert.equal(ahead.key, own.key);
  assert.equal(ahead.key, actorReadKey("player", own.params));
  // The clubs' levels, where the view shows them only.
  assert.deepEqual(levels, []);
  await asked(page("p_Ab12C4"), () => readSeasonAhead(f, "p_Ab12C4", "2025/2026", { levels: true }));
  assert.deepEqual(levels, ["2025/2026"]);
});

test("PS3 nothing is asked for the season shown, an unknown season or player, or an API that cannot", async () => {
  for (const [context, id, season] of [
    [f, "p_Ab12C2", "2026/2027"],
    [f, "p_Ab12C2", ""],
    [f, "p_Ab12C2", "1999/2000"],
    [f, "nobody", "2025/2026"],
    [{ ...f, manifest: null }, "p_Ab12C2", "2025/2026"],
    [{ ...f, manifest: { ...manifest, capabilities: {} } }, "p_Ab12C2", "2025/2026"],
  ])
    assert.equal((await asked(page("p_Ab12C2"), () => readSeasonAhead(context, id, season))).length, 0);
});

test("PS4 a read that fails keeps nothing and throws nothing: the page asks again", async () => {
  const id = "p_Ab12C3";
  const lost = [];
  const listen = (error) => lost.push(error);
  process.on("unhandledRejection", listen);
  await asked(page(id), () => readSeasonAhead(f, id, "2025/2026", { levels: true }));
  await tick();
  process.off("unhandledRejection", listen);
  assert.deepEqual(lost, []);
  const { key } = actorIntent(page(id, "&season=2025%2F2026"), page(id), f);
  assert.equal(cachedResource(key), undefined);
});

test("PS5 the page keeps its publication while it reads the manifest's details", () => {
  const slim = { publicationVersion: "7", slim: true };
  const full = { publicationVersion: "8", seasons };
  assert.deepEqual(heldManifestDetails(full, slim), { publicationVersion: "7", seasons });
  // The regular check, and a manifest without a publication, are taken as they come.
  assert.equal(heldManifestDetails(full, null), full);
  assert.equal(heldManifestDetails(full, {}), full);
  assert.equal(heldManifestDetails(undefined, slim), undefined);
});

/** The page's manifest as FootballContext reads it: one request for all who ask, `answer()` ends it at publication 8. */
function pageManifest() {
  const cache = createResourceCache(), reads = manifestReads();
  let answer;
  const load = () => cache.load("manifest", () => reads.read(() => new Promise((resolve) => (answer = () => resolve({ publicationVersion: "8", seasons })))), { force: true });
  return {
    details: () => (reads.hold({ publicationVersion: "7", slim: true }), load().finally(reads.release)),
    refresh: () => (reads.release(), load()),
    answer: () => answer(),
    publication: () => cache.value("manifest")?.publicationVersion,
  };
}

test("PS7 a read refused for its old publication while the details come: the page takes the new one", async () => {
  const alone = pageManifest(), details = alone.details();
  await tick();
  alone.answer();
  await details;
  assert.equal(alone.publication(), "7");
  // Every later request takes the publication as it comes: the hold ends with the details.
  const check = alone.refresh();
  await tick();
  alone.answer();
  await check;
  assert.equal(alone.publication(), "8");
  // Refused in the middle, or the regular check on its way when the details are asked: one request, the new publication.
  for (const order of [["details", "refresh"], ["refresh", "details"]]) {
    const page = pageManifest(), both = [];
    for (const ask of order) {
      both.push(page[ask]());
      await tick();
    }
    page.answer();
    await Promise.all(both);
    assert.equal(page.publication(), "8", order.join(" then "));
  }
});

test("PS8 the menu's guess is not made for a reader who saves data or on a very slow line; the tap is", async (t) => {
  const line = (connection) => Object.defineProperty(globalThis, "navigator", { value: { connection }, configurable: true, writable: true });
  const before = Object.getOwnPropertyDescriptor(globalThis, "navigator");
  t.after(() => before && Object.defineProperty(globalThis, "navigator", before));
  for (const [i, [connection, reads]] of [[undefined, 1], [{ effectiveType: "3g" }, 1], [{ saveData: true, effectiveType: "4g" }, 0], [{ effectiveType: "2g" }, 0], [{ effectiveType: "slow-2g" }, 0]].entries()) {
    const id = `p_Ab12D${i}`;
    line(connection);
    assert.equal((await asked(page(id), () => readSeasonBefore(f, id, seasons))).length, reads, JSON.stringify(connection));
    assert.equal((await asked(page(id), () => readSeasonAhead(f, id, "2024/2025"))).length, 1);
  }
});

test("PS6 the filters ask at the tap and at the menu's opening, and the manifest's own read is the held one", async () => {
  const read = (path) => readFile(new URL(`../dashboard/frontend/src/${path}`, import.meta.url), "utf8");
  const filters = await read("components/PlayerProfileFilters.jsx");
  assert.match(filters, /onOpen=\{\(\) =>\s*readSeasonBefore\(f, f\.entityId, seasons, \{ levels \}\)\s*\}/);
  assert.match(filters, /readSeasonAhead\(f, f\.entityId, season, \{ levels \}\);\s*f\.changeSeason\(season\);/);
  const context = await read("hooks/FootballContext.jsx");
  assert.match(context, /manifestRead\.read\(\(\) => json\("\/api\/dashboard\/manifest"/);
  assert.match(context, /manifestRead\.release\(\);\s*return refreshCurrentManifest\(\);/);
  assert.match(context, /manifestRead\.hold\(raw\);\s*void Promise\.resolve\(refreshCurrentManifest\(\)\)/);
});
