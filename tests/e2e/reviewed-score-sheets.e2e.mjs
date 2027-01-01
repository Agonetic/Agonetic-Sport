// Run against the public match shell with its normal grouped response.
// The reviewed archive supplements these exact empty fixtures only.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { mkdir, writeFile } from "node:fs/promises";
import { join } from "node:path";

const { chromium } = createRequire(import.meta.url)(
  process.env.PLAYWRIGHT_CORE || "playwright-core",
);
const [, , origin, out] = process.argv;
await mkdir(out, { recursive: true });
const browser = await chromium.launch();
const errors = [],
  proof = [];

try {
  const page = await browser.newPage({ locale: "fr-FR" });
  page.on("pageerror", (e) => errors.push(e.message));
  // Reuse the publication that served these pages. An obsolete version
  // correctly stops before the browser can read the substitute teams.
  const manifest = new URL("/api/dashboard/manifest", origin);
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (request.method() === "GET" && url.pathname.endsWith(manifest.pathname))
      manifest.href = url.href;
  });
  const open = async (id, width = 390) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto(new URL("/matchs?id=" + id, origin).href, {
      waitUntil: "networkidle",
    });
    if (await page.locator(".consent button").last().isVisible())
      await page.locator(".consent button").last().click();
    await page.locator(".ms-score").waitFor();
    const text = await page.locator(".ms-banner").innerText();
    proof.push({ id, text });
    return text;
  };
  const tab = async (name) => {
    await page.getByRole("tab", { name, exact: true }).first().click();
    await page.waitForLoadState("networkidle");
  };
  const stats = async () => {
    await tab("Statistiques");
    await page.locator(".stats-section").first().waitFor();
    assert.ok(
      await page
        .getByRole("heading", { name: "Statistiques équipes", exact: true })
        .isVisible(),
      "the existing team statistics heading stays above the card totals",
    );
    const clubs = page.locator(".stats-board-head .stats-team strong");
    assert.equal(await clubs.count(), 2);
    assert.deepEqual(
      await clubs.evaluateAll((names) =>
        names
          .filter(
            (n) =>
              n.scrollWidth > n.clientWidth + 1 ||
              n.scrollHeight > n.clientHeight + 1,
          )
          .map((n) => n.textContent),
      ),
      [],
      "each card total is headed by its full club name",
    );
    return page.locator(".stats-section").allInnerTexts();
  };

  // Only the licensed fixtures may load the separate data file.
  const dataPath = "/data/reviewed-score-sheets.json";
  let reads = 0;
  page.on("request", (req) => {
    if (new URL(req.url()).pathname === dataPath) ++reads;
  });
  assert.match(await open("m_v0817568"), /Seul le résultat/);
  assert.equal(reads, 0);
  const miramar = await open("m_v0817768");
  assert.match(
    await page.locator("main").innerText(),
    /Les minutes des buts sont indisponibles/,
  );
  assert.ok(reads > 0, "licensed data was loaded on the target");
  const file = await page.request.get(new URL(dataPath, origin).href);
  assert.ok(file.ok());
  const { matches, credits } = await file.json();
  assert.equal(Object.keys(matches).length, 36);
  assert.equal(credits, "/data/league-goals-credits.txt");
  const issue = await page.request.get(new URL(credits, origin).href);
  assert.ok(issue.ok());
  const attribution = await issue.text();
  for (const id of Object.keys(matches)) assert.ok(attribution.includes(id));
  assert.match(miramar, /Oliver Whyte\s*×2/);
  assert.match(miramar, /Harry Chote/);
  assert.doesNotMatch(miramar, /′|Seul le résultat/);
  assert.equal(await page.locator("[data-event]").count(), 0);
  await tab("Compositions");
  const xi = page.locator('[data-lineups="played"]');
  assert.match(await xi.innerText(), /Zac Jones/);
  assert.match(await xi.innerText(), /Sam Mason-Smith/);
  assert.equal(await xi.locator("a, button, [data-lineup-pitch]").count(), 0);

  const honved = await open("m_v0817635", 320);
  assert.match(honved, /Lukács Bőle/);
  assert.doesNotMatch(honved, /′/);
  await tab("Compositions");
  assert.match(await xi.innerText(), /Eppel/);
  assert.match(await xi.innerText(), /Bárány/);
  const discipline = (await stats()).join(" ");
  assert.match(discipline, /Cartons rouges/i);
  assert.doesNotMatch(discipline, /Cartons jaunes|Possession|Tirs/i);

  await open("m_v0817315");
  const goals = page.locator('[data-event="goal"]');
  assert.equal(await goals.count(), 5);
  assert.equal(await goals.nth(1).getAttribute("data-side"), "home");
  assert.match(await goals.nth(1).innerText(), /40′[\s\S]*Tomislav Valentić/);

  await open("m_v0817789");
  assert.equal(await goals.count(), 2);
  assert.match(
    await goals.last().innerText(),
    /76′[\s\S]*Adrian Petre[\s\S]*Penalty/i,
  );

  assert.doesNotMatch(await open("m_v0817161"), /Seul le résultat/);
  assert.match((await stats()).join(" "), /Cartons jaunes/i);

  // The recorded injury interval overlaps a confirmed start. The
  // opponent and the other Slovan absences still belong on this match.
  await open("m_v0818673");
  await tab("Compositions");
  await xi.getByText("Blackman", { exact: true }).waitFor();
  const absent = page.locator("li[data-kind] strong");
  await absent.filter({ hasText: "V. Weiss" }).first().waitFor();
  const names = await absent.allInnerTexts();
  assert.ok(names.includes("Péter Varga"));
  assert.ok(!names.includes("César Blackman"), "a starter cannot be absent");
  // A scorer and an absent teammate sharing a surname are distinct people.
  await open("m_v0817952");
  await tab("Compositions");
  await absent.filter({ hasText: "J. Šutalo" }).first().waitFor();

  // A real match ID alone cannot authorize an attachment.
  const path = "/api/matches/m_v0817768";
  // Use the browser summary for this control, so the server does not prefill the original teams.
  let changed = 0;
  await page.route("**" + path + "/**", async (route) => {
    const name = new URL(route.request().url()).pathname;
    if (![path + "/summary", path + "/page"].includes(name))
      return route.continue();
    const response = await route.fetch();
    const json = await response.json();
    const match = (json.data.parts?.[path + "/summary"].body ?? json).data
      .match;
    match.away.id = "t_v0000000";
    ++changed;
    await route.fulfill({ response, json });
  });
  const current = await page.request.get(manifest.href);
  assert.ok(current.ok());
  const { publicationVersion } = await current.json();
  assert.ok(publicationVersion);
  const unrelated = await open(
    "m_v0817768&v=" + encodeURIComponent(publicationVersion),
  );
  assert.ok(changed);
  assert.match(
    await page.locator(".ms-away").getAttribute("href"),
    /t_v0000000/,
  );
  assert.match(unrelated, /Seul le résultat/);
  assert.doesNotMatch(unrelated, /Whyte/);
  assert.deepEqual(errors, []);
} finally {
  await writeFile(
    join(out, "checks.json"),
    JSON.stringify({ proof, errors }, null, 2),
  );
  await browser.close();
}
