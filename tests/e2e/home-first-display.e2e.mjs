// E2E — the home's first display: what a finger can touch, what an eye can read, and what the browser does twice.
// Written before the code (Lighthouse 13.9 on the home, 31 December 2026: mobile 54 to 63, blocking time 1 to 1.5 s).
//
// PLAYWRIGHT_CORE=... node tests/e2e/home-first-display.e2e.mjs URL OUTPUT
// URL: a production build (`next start`) with a week that has matches played and to come and a match of the week.
// Options (environment): WIDTHS (320,390,768,1350), THEMES (light,dark), CHROME_PATH (another Chromium).
//
// Failure modes and expected outcomes:
//  T1 In the strip, a club's link is 16 to 18 px high on a phone, 22 px between two of them, and the match's link is
//     15 px high on a computer: a finger opens the neighbour's page. -> every link of a card is at least 24 × 24 px,
//     no two of them share a point, and a touch anywhere in a link's box opens that link.
//  T2 The larger links move or grow the cards. -> in a card, the names stay on the middle of their row, the rows keep
//     their order and the card is no higher than its three rows and its padding.
//  T3 The keyboard loses a link. -> Tab goes through the match, the home club, then the away club of a card.
//  C1 Small text is too pale on its card (the day beside the matches, « Meilleure note du match », the charts' axes).
//     -> each text of the home reaches 4.5:1 (3:1 from 24 px, or from 18.66 px in bold), in both themes, with the
//     pointer on the best player's row too.
//  R1 Once React runs, the shared data is rebuilt several times with the same content and each time the whole home is
//     drawn again (11 times, one blocking task). -> the address of a match of the strip is built at most REDRAWS times
//     while the page opens, on a page made two minutes before too (its clock then moves). Counted from outside: each drawing of the strip builds its addresses again.
//  I1 The crests of the recent form are read at once on a phone, two screens under the first one. -> not asked for at
//     the top of the page; there once scrolled to.
//  N1 A match in play and a national teams' result, absent on most weeks, keep the small links and the pale texts; or
//     the cards, no longer drawn at each change of the shared data, miss one that counts. -> once other competitions
//     are chosen (the answer is written below), the strip shows that answer's matches, and T1, T2 and C1 hold on them.
//  X1 A page error or a hydration error. -> none.
import { createRequire } from "node:module";
import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || "playwright-core");
const [, , url, out = "/tmp/home-first-display"] = process.argv;
if (!url) throw new Error("usage: home-first-display.e2e.mjs URL OUTPUT");
const list = (name, fallback) => (process.env[name] || fallback).split(",");
const WIDTHS = list("WIDTHS", "320,390,768,1350").map(Number);
const THEMES = list("THEMES", "light,dark");
// The hydration, then the browser's own time, a drawing that gives way to the rest and can start again a few times.
const REDRAWS = 5;
await mkdir(out, { recursive: true });
const browser = await chromium.launch({ executablePath: process.env.CHROME_PATH || undefined });
const failures = [];
const evidence = [];

/** In the page, before its scripts: how many times each match's address is built. */
function countAddresses() {
  const built = (window.__built = {});
  const Native = window.URLSearchParams;
  window.URLSearchParams = class extends Native {
    constructor(init) {
      super(init);
      if (init && Object.hasOwn(init, "sourceSeason") && init.id) built[init.id] = (built[init.id] || 0) + 1;
    }
  };
}

/** In the page: the strip's cards in view, their links' boxes and what a touch in each of them opens. */
function readStrip() {
  const problems = [];
  const strip = document.querySelector(".home-ticker");
  const inside = strip.getBoundingClientRect();
  let cards = 0;
  for (const card of strip.querySelectorAll(".home-tick")) {
    const box = card.getBoundingClientRect();
    if (box.left < inside.left - 1 || box.right > inside.right + 1) continue;
    cards += 1;
    const links = [...card.querySelectorAll("a")].map((node) => ({
      node,
      name: `${node.className} « ${node.innerText.replace(/\s+/g, " ").trim()} »`,
      r: node.getBoundingClientRect(),
    }));
    for (const { node, name, r } of links) {
      if (r.width < 24 || r.height < 24) problems.push(`T1 ${name}: ${r.width.toFixed(1)} × ${r.height.toFixed(1)} px`);
      for (const x of [r.left + 2 + r.height / 2, (r.left + r.right) / 2, r.right - 2 - r.height / 2])
        for (const y of [r.top + 1, (r.top + r.bottom) / 2, r.bottom - 1])
          if (document.elementFromPoint(x, y)?.closest("a") !== node) problems.push(`T1 ${name}: a touch at ${Math.round(y - r.top)} px opens something else`);
    }
    links.forEach((a, i) =>
      links.slice(i + 1).forEach((b) => {
        const shared = Math.min(a.r.bottom, b.r.bottom) - Math.max(a.r.top, b.r.top);
        if (shared > 0.1) problems.push(`T1 ${a.name} and ${b.name} share ${shared.toFixed(1)} px`);
      }),
    );
    const rows = [...card.querySelectorAll(".home-tick-team")].map((row) => {
      const r = row.getBoundingClientRect();
      const style = getComputedStyle(row);
      const top = r.top + parseFloat(style.borderTopWidth) + parseFloat(style.paddingTop);
      const bottom = r.bottom - parseFloat(style.borderBottomWidth) - parseFloat(style.paddingBottom);
      const text = row.querySelector("span:not(.crest):not(.national-flag):not(.image-fallback)").getBoundingClientRect();
      return { middle: (top + bottom) / 2, text: (text.top + text.bottom) / 2 };
    });
    for (const row of rows) if (Math.abs(row.middle - row.text) > 0.6) problems.push(`T2 a name is ${(row.text - row.middle).toFixed(1)} px off its row's middle`);
    // As drawn before: 22 to 24 px between the two rows of a phone, 27 on a computer; 77 to 83 px, 88 px high.
    if (rows[1].middle - rows[0].middle > (innerWidth <= 640 ? 24 : 27.1)) problems.push("T2 the rows moved apart");
    if (box.height > (innerWidth <= 640 ? 83 : 88.5)) problems.push(`T2 the card is ${box.height.toFixed(1)} px high`);
  }
  if (!cards) problems.push("T1 no card in view");
  return { cards, problems };
}

/** In the page: the texts of the home too pale on what lies under them. A picture under a text is not judged. */
function readContrast() {
  const pen = Object.assign(document.createElement("canvas"), { width: 1, height: 1 }).getContext("2d", { willReadFrequently: true });
  const kept = new Map();
  const rgba = (value) => {
    if (!kept.has(value)) {
      pen.clearRect(0, 0, 1, 1);
      pen.fillStyle = value;
      pen.fillRect(0, 0, 1, 1);
      const [r, g, b, a] = pen.getImageData(0, 0, 1, 1).data;
      kept.set(value, [r, g, b, a / 255]);
    }
    return kept.get(value);
  };
  const over = (top, under) => [0, 1, 2].map((i) => top[i] * top[3] + under[i] * (1 - top[3])).concat(1);
  const light = ([r, g, b]) => {
    const [x, y, z] = [r, g, b].map((v) => ((v /= 255) <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
    return 0.2126 * x + 0.7152 * y + 0.0722 * z;
  };
  const pale = new Map();
  let judged = 0;
  const walker = document.createTreeWalker(document.querySelector("main.home-page"), NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const node = walker.currentNode.parentElement;
    if (!walker.currentNode.data.trim() || node.closest("script,style,title,[hidden],.sr-only,.image-fallback,[aria-hidden=true],[disabled]")) continue;
    const box = node.getBoundingClientRect();
    if (!box.width || !box.height || !node.checkVisibility({ opacityProperty: true, visibilityProperty: true })) continue;
    const style = getComputedStyle(node);
    const layers = [];
    let picture = false;
    let faint = 1;
    for (let at = node; at; at = at.parentElement) {
      const s = getComputedStyle(at);
      if (s.backgroundImage !== "none") picture = true;
      faint *= Number(s.opacity);
      const colour = rgba(s.backgroundColor);
      if (colour[3]) layers.push(colour);
      if (colour[3] === 1) break;
    }
    if (picture) continue;
    const under = layers.reverse().reduce((below, layer) => over(layer, below), rgba(getComputedStyle(document.documentElement).backgroundColor));
    const ink = [...rgba(node instanceof SVGElement ? style.fill : style.color)];
    ink[3] *= faint;
    const [a, b] = [light(over(ink, under)), light(under)].sort((x, y) => y - x);
    const ratio = (a + 0.05) / (b + 0.05);
    const size = parseFloat(style.fontSize);
    judged += 1;
    if (ratio < (size >= 24 || (size >= 18.66 && Number(style.fontWeight) >= 700) ? 3 : 4.5) - 0.005) {
      const parent = node.parentElement.closest("[class]");
      const key = `${node.tagName.toLowerCase()}.${node.getAttribute("class") || ""} in .${parent?.getAttribute("class")}`;
      if (!pale.has(key)) pale.set(key, `C1 ${key} « ${walker.currentNode.data.trim().slice(0, 30)} »: ${ratio.toFixed(2)}:1`);
    }
  }
  return { judged, problems: [...pale.values()] };
}

/** The home of other competitions: a national teams' result, a club's, a match in play and one to come. */
function otherHome(generation) {
  const now = Date.now();
  const time = (hours) => new Date(now + hours * 3_600_000).toISOString();
  const day = (iso) => new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Paris" }).format(new Date(iso));
  // The current week, Monday to Sunday: the results of another one are left out.
  const today = new Date(`${day(time(0))}T12:00:00Z`);
  const weekday = (n) => new Date(+today + (n - ((today.getUTCDay() + 6) % 7)) * 86_400_000).toISOString().slice(0, 10);
  const league = { id: "l_4WFCIZ", name: "Premier League" };
  const coming = (id, hours, status, home, away) => ({
    fixture: { id, season: "2026/2027", date: day(time(hours)), time_utc: time(hours), status, league, home_team: { id: `t_${id}h`, name: home }, away_team: { id: `t_${id}a`, name: away } },
    time: now + hours * 3_600_000,
    day: day(time(hours)),
    weight: 1,
    forecast: { home: 0.5, draw: 0.3, away: 0.2 },
  });
  const played = (id, home, away) => ({
    id, season: "2026/2027", leagueId: league.id, league: league.name, date: day(time(-20)), timeUtc: time(-20),
    home: { id: `t_${id}h`, name: home, score: 2, xg: 1.5 }, away: { id: `t_${id}a`, name: away, score: 1, xg: 0.5 },
  });
  return {
    meta: { generation },
    data: {
      period: { start: weekday(0), end: weekday(6), current: true },
      results: [played("m_e2eone", "Joué Domicile", "Joué Extérieur")],
      internationals: [{ id: "m_e2enat", tournament: "Friendly", date: day(time(-20)), home: { id: "n_FRA", name: "France", score: 3, page: true }, away: { id: "n_BRA", name: "Brazil", score: 1, page: true } }],
      billboard: [coming("m_e2elive", -0.5, "in_play", "Direct Domicile", "Direct Extérieur"), coming("m_e2enext", 5, "not_started", "Futur Domicile", "Futur Extérieur")],
      billboardWindow: { start: day(time(-24)), end: day(time(48)) },
      ranks: [], tables: [], highlights: [], others: [], otherMatches: [], competitions: [], defences: [],
      leaders: { goals: [], assists: [], clinical: [], wasteful: [] },
    },
  };
}

async function otherCompetitions(page) {
  // The site refuses an answer of another publication than the one it shows.
  const manifest = await (await page.request.get(new URL("/api/dashboard/manifest", url).href)).json();
  await page.route(/\/api\/read\/home\?/, (route) =>
    route.fulfill({ status: 200, contentType: "application/json", headers: { "access-control-allow-origin": "*" }, body: JSON.stringify(otherHome(manifest.publicationVersion)) }),
  );
  await page.locator('.home-settings-segment[data-key="competitions"]').click();
  await page.locator(".home-settings-presets button").first().click();
  await page.locator(".home-settings-action.is-filled").click();
  const problems = [];
  const shown = await page
    .locator(".home-tick", { hasText: "Direct Domicile" })
    .waitFor({ timeout: 8000 })
    .then(() => true, () => false);
  if (!shown) return ["N1 the strip kept the matches of the former competitions"];
  const kinds = await page.evaluate(() => [...document.querySelectorAll(".home-tick")].map((card) => card.dataset.tick || "national"));
  // The visitor's country can add matches to come of its own.
  if ([...new Set(kinds)].sort().join() !== "live,national,result,upcoming") problems.push(`N1 the strip shows ${kinds.join()}`);
  // Each card in turn: a phone shows two at a time.
  for (let i = 0; i < kinds.length; i += 1) {
    await page.evaluate((n) => {
      const strip = document.querySelector(".home-ticker");
      const card = strip.querySelectorAll(".home-tick")[n];
      strip.scrollLeft += card.getBoundingClientRect().left - strip.getBoundingClientRect().left;
    }, i);
    problems.push(...(await page.evaluate(readStrip)).problems.map((line) => `N1 ${line}`));
  }
  problems.push(...(await page.evaluate(readContrast)).problems.map((line) => `N1 ${line}`));
  return [...new Set(problems)];
}

async function look(width, theme) {
  const phone = width <= 640;
  const label = `${width}-${theme}`;
  const context = await browser.newContext({
    viewport: { width, height: phone ? 823 : 940 },
    isMobile: phone,
    hasTouch: phone,
    locale: "fr-FR",
    timezoneId: "Europe/Paris",
    colorScheme: theme,
  });
  const page = await context.newPage();
  const problems = [];
  const images = new Set();
  page.on("pageerror", (error) => problems.push(`X1 ${error.message.slice(0, 200)}`));
  page.on("console", (m) => {
    if (m.type() === "error" && /hydrat|Minified React|TypeError|ReferenceError/i.test(m.text())) problems.push(`X1 ${m.text().slice(0, 200)}`);
  });
  page.on("request", (request) => {
    if (request.resourceType() === "image") images.add(request.url());
  });
  await page.addInitScript(countAddresses);
  // A page is often kept a few minutes before it is asked for: half of the visits read it two minutes later.
  if (theme === "dark")
    await page.addInitScript(() => {
      const real = Date.now;
      Date.now = () => real() + 120_000;
    });
  await page.goto(url, { waitUntil: "load", timeout: 45_000 });
  await page.locator(".home-race, .home-season-tables, .home-streak").first().waitFor({ state: "attached", timeout: 15_000 });
  await page.waitForLoadState("networkidle");

  // The matches of the strip, each by the number of links to it in the page; the middle one, since a match can also
  // be in a small list that draws itself again when its own read answers.
  const drawings = await page.evaluate(() => {
    const ids = [...document.querySelectorAll(".home-tick a.home-tick-top")].map((a) => new URL(a.href).searchParams.get("id"));
    const times = ids.map((id) => (window.__built[id] || 0) / Math.max(1, document.querySelectorAll(`main a[href*="id=${id}"]`).length));
    return times.sort((a, b) => a - b);
  });
  const redraws = drawings[Math.floor(drawings.length / 2)] || 0;
  if (!redraws) problems.push("R1 no address counted");
  if (redraws > REDRAWS) problems.push(`R1 the strip was drawn ${redraws.toFixed(1)} times while the page opened`);

  const strip = await page.evaluate(readStrip);
  problems.push(...strip.problems);
  const contrast = await page.evaluate(readContrast);
  if (contrast.judged < 40) problems.push(`C1 only ${contrast.judged} texts judged`);
  problems.push(...contrast.problems);

  const forms = () =>
    page.evaluate(() => {
      const bars = [...document.querySelectorAll(".home-potw-bar time")];
      const top = bars.length ? bars[0].getBoundingClientRect().top - innerHeight : 0;
      const photos = bars.flatMap((bar) => [...bar.querySelectorAll("img")]);
      // A club may already be in the featured score or on the visible ticker.
      // Its existing request is not caused by an appearance below the fold.
      const shared = new Set([...document.images].filter((i) => {
        if (photos.includes(i)) return false;
        const r = i.getBoundingClientRect();
        return r.width && r.height && r.right > 0 && r.left < innerWidth && r.top < innerHeight;
      }).map((i) => i.currentSrc || i.src));
      return {
        bars: bars.length, away: Math.round(top),
        images: photos.map((image) => image.currentSrc || image.src).filter((src) => !shared.has(src)),
        exposed: photos.filter((i) => i.getBoundingClientRect().width).length,
      };
    });
  const before = await forms();
  if (before.bars && before.away > 500 && (before.images.some((src) => images.has(src)) || (width <= 480 && before.exposed)))
    problems.push(`I1 ${before.images.filter((src) => images.has(src)).length} unique crests requested, ${before.exposed} drawable ${before.away} px below view`);

  const order = await page.evaluate(() => {
    const card = document.querySelector(".home-tick[data-ticker-anchor], .home-tick[data-tick]");
    card.querySelector("a").focus({ preventScroll: true });
    return [...card.querySelectorAll("a")].map((a) => a.href);
  });
  const reached = [];
  for (let i = 0; i < order.length; i += 1) {
    reached.push(await page.evaluate(() => document.activeElement.href));
    await page.keyboard.press("Tab");
  }
  if (order.length !== 3 || reached.join() !== order.join()) problems.push(`T3 Tab goes through ${reached.length} links in another order`);

  if (before.bars) {
    await page.locator(".home-potw-form").scrollIntoViewIfNeeded();
    const drawn = await page
      .waitForFunction(() => {
        const photos = [...document.querySelectorAll(".home-potw-bar time img")];
        return photos.length > 0 && photos.every((i) => i.complete && i.naturalWidth && i.getBoundingClientRect().width);
      }, null, { timeout: 6000 })
      .then(() => true, () => false);
    if (!drawn) problems.push("I1 a crest of the recent form is missing once on screen");
  }
  const best = page.locator(".home-motm");
  if (!phone && (await best.count())) {
    await best.hover();
    const hovered = await page.evaluate(readContrast);
    problems.push(...hovered.problems.filter((line) => line.includes("home-motm") && !problems.includes(line)));
  }
  await page.evaluate(() => scrollTo(0, 0));
  await page.screenshot({ path: path.join(out, `${label}.png`) });
  // A highlighted team must not make its neighbours' links or games in hand unreadable.
  const teams = page.locator(".home-race-row");
  const ranked = await teams.count();
  if (ranked) {
    // The leader starts in colour. Track the runner-up's actual line through
    // the SVG reordering so a focus change that does nothing cannot pass.
    await page.mouse.move(0, 0);
    // A sanction can leave only one certain place in a partial table.
    const team = teams.nth(ranked > 1 ? 1 : 0);
    const line = ranked > 1 && await page.locator('.home-race-chart path[stroke="var(--chart-rest)"]').first().elementHandle();
    const checkRace = async () => {
      const reading = await page.evaluate(readContrast);
      for (const line of reading.problems) {
        if (!contrast.problems.includes(line) && !problems.includes(line)) problems.push(line);
      }
    };
    await team.focus();
    if (line) await page.waitForFunction((path) => path.getAttribute("stroke") === "var(--club)", line);
    await checkRace();
    await team.evaluate((link) => link.blur());
    if (line) await page.waitForFunction((path) => path.getAttribute("stroke") === "var(--chart-rest)", line);
    if (!phone) {
      await team.hover();
      await checkRace();
      const chart = page.locator(".home-race-chart");
      for (const league of await page.locator(".home-race .home-tabs-scroll button").all()) {
        await league.click();
        await chart.scrollIntoViewIfNeeded();
        const box = await chart.boundingBox();
        await chart.hover({ position: { x: box.width - 4, y: box.height / 2 } });
        if (await page.locator(".home-race .is-pending small").count()) {
          await checkRace();
          break;
        }
      }
      await page.mouse.move(0, 0);
    }
  }
  problems.push(...(await otherCompetitions(page)));
  await page.locator(".home-ticker").screenshot({ path: path.join(out, `${label}-other.png`) }).catch(() => {});
  evidence.push({ label, cards: strip.cards, texts: contrast.judged, redraws, images: images.size, form: before, problems });
  failures.push(...problems.map((line) => `${label}: ${line}`));
  await context.close();
}
try {
  for (const theme of THEMES) await Promise.all(WIDTHS.map((width) => look(width, theme)));
} finally {
  await browser.close();
}
evidence.sort((a, b) => a.label.localeCompare(b.label, "en", { numeric: true }));
await writeFile(path.join(out, "evidence.json"), JSON.stringify({ url, evidence }, null, 1));
for (const e of evidence) console.log(`${e.label}: ${e.cards} cards, ${e.texts} texts, ${e.redraws.toFixed(1)} drawings, ${e.images} images, ${e.problems.length} problems`);
console.log(failures.length ? `\nFAILED (${failures.length})\n${failures.join("\n")}` : "\nPASSED");
process.exitCode = failures.length ? 1 : 0;
