// E2E — a player whose club plays a calendar-year season opens on it from January to June, whatever led to his page.
// Written with docs/audits/2026-12-26/FAILURE_MODES_PLAYER_CALENDAR_YEAR.md (its numbers are in the names).
//
// The live data, dated as in spring by tests/e2e/support/dated-api.mjs: the site is on SITE and the clubs of Brazil's Serie A and of MLS are on
// AHEAD, which holds their « 2026 ». The players are found in the data: nothing here is to edit next season but the two seasons below.
//
//  B1  A Brazilian player by his bare address: the served HTML and the page are on AHEAD; the browser reads his SITE season at no time.
//  B2  His address with SITE: kept.
//  B3  The same player from the search: his page never shows SITE, on the way to AHEAD.
//  A8  A player of a European club, by address and from the search: SITE.
//  C3  From the Brazilian on AHEAD: the directory opens on SITE; then a European opens on SITE.
//  B5  The directory opened after his page, by its own address, is on SITE.
//  S   SITE chosen in his page's selector is shown, and stays after a reload.
//  X   No page error.
//
// Run, on a build made with NEXT_PUBLIC_API_ORIGIN=http://127.0.0.1:3899 (in dashboard/: NEXT_PUBLIC_API_ORIGIN=… bun run build):
//   PLAYWRIGHT_CORE=<playwright-core> node tests/e2e/player-calendar-season.e2e.mjs <evidence dir>
// It starts the dated API (3899) and `next start` (3423) itself, and stops them. Exit code 1 when a check fails.
import { spawn } from "node:child_process";
import { createRequire } from "node:module";
import { existsSync, readdirSync } from "node:fs";
import { mkdir, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { startDatedApi } from "./support/dated-api.mjs";

const SITE = "2025/2026", AHEAD = "2026/2027", BASE = "http://127.0.0.1:3423";
const out = process.argv[2] || path.join(os.tmpdir(), "player-calendar-season-e2e");
await mkdir(out, { recursive: true });

/** The first playwright-core of this computer whose browser is installed. */
async function launch() {
  const npx = path.join(os.homedir(), ".npm/_npx");
  const roots = [process.env.PLAYWRIGHT_CORE, ...(existsSync(npx) ? readdirSync(npx).map((d) => path.join(npx, d, "node_modules/playwright-core")) : [])];
  for (const root of roots.filter((p) => p && existsSync(path.join(p, "package.json")))) {
    const made = await createRequire(import.meta.url)(root).chromium.launch().catch(() => null);
    if (made) return made;
  }
  throw new Error("no playwright-core with its browser: set PLAYWRIGHT_CORE");
}
const browser = await launch();

const results = [];
const check = (id, actual, pass) => {
  results.push({ id, actual, pass: Boolean(pass) });
  console.log(`${pass ? "PASS" : "FAIL"} ${id}\n      ${JSON.stringify(actual).slice(0, 500)}`);
};

const api = await startDatedApi({ port: 3899, site: SITE, ahead: AHEAD, leagues: ["l_1D8Xrl", "l_0eg6C9"] });
/** The regular of a club: the player with the most minutes in a season. */
async function regular(team, season) {
  const minutes = new Map(), names = new Map();
  const query = new URLSearchParams({ season, team, leagues: "all", detail: "summary", include: "appearances", limit: "25" });
  for (const row of (await api.read(`/api/read/club?${query}`)).data.appearances) {
    if (row.teamId !== team) continue;
    minutes.set(row.playerId, (minutes.get(row.playerId) || 0) + (row.minutes || 0));
    names.set(row.playerId, row.name);
  }
  const [id] = [...minutes].sort((a, b) => b[1] - a[1])[0];
  return { id, name: names.get(id) };
}
const [brazilian, european] = await Promise.all([regular("t_1RYE8n", AHEAD), regular("t_4XayA9", SITE)]);
console.log("Palmeiras", brazilian, "| European club", european);

// A server left by a run that broke would answer with an older build's files.
if (await fetch(BASE).then(() => true, () => false)) throw new Error(`${BASE} is already taken: stop that server first`);
const next = fileURLToPath(new URL("../../dashboard/node_modules/next/dist/bin/next", import.meta.url));
const site = spawn(process.execPath, [next, "start", "frontend", "--hostname", "127.0.0.1", "--port", "3423"], {
  cwd: fileURLToPath(new URL("../../dashboard", import.meta.url)), env: { ...process.env, NEXT_PUBLIC_API_ORIGIN: "http://127.0.0.1:3899" }, stdio: "ignore",
});
for (let i = 0; i < 60; i++) {
  if (await fetch(`${BASE}/mentions-legales`).then(() => true, () => false)) break;
  await new Promise((resolve) => setTimeout(resolve, 500));
}
const errors = [];
async function newPage() {
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, locale: "fr-FR", timezoneId: "Europe/Paris" });
  await context.addCookies([{ name: "vega.lang", value: "fr", url: BASE }]);
  const page = await context.newPage();
  await page.addInitScript(() => {
    localStorage.setItem("vega.consent.v1", JSON.stringify({ measurement: false, at: "2026-11-25T12:00:00Z" }));
    // Every season the player's page has shown, in order: a flash of the other one is seen here.
    window.shownSeasons = [];
    const look = () => {
      const bar = [...document.querySelectorAll(".player-bar")].find((node) => !node.closest("[hidden]"));
      const season = bar?.textContent.match(/20\d\d[/–-]\d{2,4}/)?.[0];
      const name = [...document.querySelectorAll(".player-profile-name")].find((node) => !node.closest("[hidden]"))?.textContent;
      const text = season && name && `${season} ${name}`;
      if (text && window.shownSeasons.at(-1) !== text) window.shownSeasons.push(text);
    };
    new MutationObserver(look).observe(document, { childList: true, subtree: true, characterData: true });
  });
  page.on("pageerror", (error) => errors.push(String(error).slice(0, 200)));
  page.reads = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (url.pathname === "/api/read/player") page.reads.push(`${url.searchParams.get("player")} ${url.searchParams.get("season")}`);
  });
  return page;
}
const settled = async (page) => {
  await page.waitForSelector(".player-bar", { timeout: 20_000 });
  await page.waitForLoadState("networkidle", { timeout: 15_000 }).catch(() => {});
  await page.waitForTimeout(400);
};
const shown = (page) => page.evaluate(() => window.shownSeasons);
/** The page of this player was shown, on this season alone (the page left behind may still be on screen when a link is followed). */
const same = (list, season, player) => {
  const his = list.filter((text) => text.includes(player.name));
  return his.length > 0 && his.every((text) => text.slice(0, 4) === season.slice(0, 4));
};
async function search(page, player) {
  await page.keyboard.press("Control+k");
  await page.keyboard.type(player.name, { delay: 15 });
  const result = page.locator(`a[href*="${player.id}"]`).first();
  await result.waitFor({ timeout: 15_000 });
  const href = await result.getAttribute("href");
  await page.evaluate(() => (window.shownSeasons = []));
  await result.click();
  await page.waitForURL((url) => url.searchParams.get("id") === player.id, { timeout: 15_000 });
  await settled(page);
  return href;
}

try {
  let page = await newPage();
  const still = await (await browser.newContext({ javaScriptEnabled: false, locale: "fr-FR" })).newPage();
  await still.goto(`${BASE}/joueurs?id=${brazilian.id}`);
  const served = await still.locator(".player-bar").allTextContents();
  await page.goto(`${BASE}/joueurs?id=${brazilian.id}`);
  await settled(page);
  check("B1 the served HTML is on the season ahead", served, served.length && served.every((text) => text.startsWith(AHEAD)));
  check("B1 the page shows it alone", await shown(page), same(await shown(page), AHEAD, brazilian));
  check("B1 the browser does not read the other season", page.reads, !page.reads.includes(`${brazilian.id} ${SITE}`));
  check("B1 the address says it", page.url(), new URL(page.url()).searchParams.get("season") === AHEAD);
  await page.screenshot({ path: path.join(out, "brazilian.png") });

  const directory = await page.locator('a[href^="/joueurs"]').evaluateAll((links) => links.map((link) => link.getAttribute("href")).find((href) => !href.includes("id=")));
  check("C3 the directory's link from his page", directory, directory && !directory.includes(encodeURIComponent(AHEAD)));
  check("A8 C3 a European after him, from the search", { href: await search(page, european), shown: await shown(page) }, same(await shown(page), SITE, european));
  await page.goto(`${BASE}/joueurs`);
  await page.waitForLoadState("networkidle").catch(() => {});
  check("B5 the directory afterwards", page.url(), !page.url().includes(encodeURIComponent(AHEAD)));

  page = await newPage();
  await page.goto(`${BASE}/clubs`);
  await page.waitForLoadState("networkidle").catch(() => {});
  const href = await search(page, brazilian);
  check("B3 from the search, never the finished season on screen", { href, shown: await shown(page), url: page.url() }, same(await shown(page), AHEAD, brazilian));
  await page.screenshot({ path: path.join(out, "brazilian-from-search.png") });

  page = await newPage();
  await page.goto(`${BASE}/joueurs?id=${brazilian.id}&season=${encodeURIComponent(SITE)}`);
  await settled(page);
  check("B2 the season of the address is kept", { shown: await shown(page), url: page.url() }, same(await shown(page), SITE, brazilian));

  page = await newPage();
  await page.goto(`${BASE}/joueurs?id=${european.id}`);
  await settled(page);
  check("A8 a European by his address", { shown: await shown(page), reads: page.reads }, same(await shown(page), SITE, european));

  page = await newPage();
  await page.goto(`${BASE}/joueurs?id=${brazilian.id}`);
  await settled(page);
  await page.locator(".player-bar button").first().click();
  await page.getByText(/^2025[/–-](20)?26$/).last().click();
  await page.waitForURL((url) => url.searchParams.get("season") === SITE, { timeout: 10_000 }).catch(() => {});
  await page.reload();
  await settled(page);
  check("S the season he chose stays after a reload", { shown: await shown(page), url: page.url() }, same(await shown(page), SITE, brazilian));
  check("X no page error", errors, !errors.length);
} catch (error) {
  check("the run ended", String(error).slice(0, 400), false);
} finally {
  await browser.close();
  site.kill();
  api.close();
  await writeFile(path.join(out, "evidence.json"), JSON.stringify({ SITE, AHEAD, brazilian, european, clubs: api.clubs.size, results, errors }, null, 2));
}
const failed = results.filter((result) => !result.pass).length;
console.log(`${results.length - failed}/${results.length} checks pass`);
process.exit(failed ? 1 : 0);
