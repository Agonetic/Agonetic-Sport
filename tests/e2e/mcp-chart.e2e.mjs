// E2E — the chart of a read inside an application (backend/assistant/src/mcp/charts.mjs, view/chart.js): the MCP server gives
// the page and the result, the host's side is the official bridge (@modelcontextprotocol/ext-apps, AppBridge), and the page
// runs in a sandboxed frame under the policy the specification imposes: nothing is loaded, nothing is reached.
// Failure modes: backend/assistant/FAILURE_MODES.md, M31 and M36. Not covered: Claude and ChatGPT themselves.
//
//   node tests/e2e/mcp-chart.e2e.mjs <evidence dir> [a chart as JSON, for a capture]
//   Needs bun (it bundles the bridge) and `npm ci` in backend/account and backend/assistant.
import http from "node:http";
import { execFileSync } from "node:child_process";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { createKey } from "../../backend/account/src/keys.mjs";
import { createKeyring } from "../../backend/account/src/pass.mjs";
import { createApi } from "../../backend/assistant/src/tools/api.mjs";
import { createMcp } from "../../backend/assistant/src/mcp/server.mjs";
import { fakeApi } from "../../backend/assistant/test/fixtures/api.mjs";
import { ADDRESS, fakeStore, listen, NOW, SITE } from "../../backend/assistant/test/mcp-support.mjs";

const ASSISTANT = new URL("../../backend/assistant/", import.meta.url);
const requireAssistant = createRequire(new URL("package.json", ASSISTANT));
const { Client, StreamableHTTPClientTransport } = await import(pathToFileURL(requireAssistant.resolve("@modelcontextprotocol/client")).href);
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT || "playwright");
const OUT = path.resolve(process.argv[2] ?? "outputs/mcp-chart");
mkdirSync(OUT, { recursive: true });

const steps = [];
const record = (id, name, ok, actual) => {
  steps.push({ id, name, ok: Boolean(ok), actual });
  console.log(`${ok ? "ok " : "NOT OK"} ${id} ${name}${ok ? "" : `: ${JSON.stringify(actual)}`}`);
};

// The page and a result, from the server itself.
const key = createKey().text;
const api = createApi({ origin: "https://read.test", keyring: createKeyring({ current: "p1", keys: { p1: Buffer.alloc(32, 7) } }), fetch: fakeApi().fetch, clock: () => NOW });
const server = await listen(createMcp({ store: fakeStore({ keys: [{ text: key, accountId: "acc" }], accounts: { acc: 3 } }), api, siteOrigin: SITE, address: ADDRESS, clock: () => NOW }));
const client = new Client({ name: "e2e", version: "1" });
await client.connect(new StreamableHTTPClientTransport(server.url, { requestInit: { headers: { authorization: `Bearer ${key}` } } }));
const tool = (await client.listTools()).tools.find(({ name }) => name === "meilleurs_joueurs");
const page = (await client.readResource({ uri: tool._meta.ui.resourceUri })).contents[0].text;
const real = await client.callTool({ name: tool.name, arguments: { statistique: "buts", competitions: ["Ligue 1"] } });
const compared = await client.callTool({ name: "comparer_joueurs", arguments: { joueurs: ["p_aaaaa1", "p_scout1"], criteres: ["buts", "xa", "precision_passes"] } });
const club = await client.callTool({ name: "analyser_club", arguments: { club: "t_aaaaa1", sujet: "buts_encaisses" } });
await client.close();
await server.close();

// The host: the official bridge, bundled, around one frame.
const HOST = `
import { AppBridge, PostMessageTransport } from ${JSON.stringify(fileURLToPath(new URL("node_modules/@modelcontextprotocol/ext-apps/dist/src/app-bridge.js", ASSISTANT)))};
window.show = async ({ result, context }) => {
  document.body.replaceChildren();
  window.opened = [];
  window.sizes = [];
  const frame = document.createElement("iframe");
  frame.sandbox = "allow-scripts";
  frame.style = "display:block;width:100%;height:120px;border:0";
  document.body.append(frame);
  const bridge = new AppBridge(null, { name: "host", version: "1" }, { openLinks: {} }, { hostContext: context });
  bridge.onsizechange = ({ height }) => { window.sizes.push(height); frame.style.height = height + "px"; };
  bridge.onopenlink = async ({ url }) => { window.opened.push(url); return {}; };
  const ready = new Promise((resolve) => (bridge.oninitialized = resolve));
  await bridge.connect(new PostMessageTransport(frame.contentWindow, frame.contentWindow));
  frame.src = "/view";
  await ready;
  await bridge.sendToolInput({ arguments: {} });
  if (result) await bridge.sendToolResult(result);
  window.bridge = bridge;
};
window.isReady = true;`;
const entry = path.join(OUT, "host.mjs");
writeFileSync(entry, HOST);
const bundle = path.join(OUT, "host.bundle.js");
execFileSync("bun", ["build", entry, "--target=browser", "--format=esm", `--outfile=${bundle}`], { stdio: ["ignore", "ignore", "inherit"] });
const POLICY = "default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'none'";
const host = http.createServer((req, res) => {
  if (req.url === "/view") return res.writeHead(200, { "content-type": "text/html; charset=utf-8", "content-security-policy": POLICY }).end(page);
  if (req.url === "/host.js") return res.writeHead(200, { "content-type": "text/javascript" }).end(readFileSync(bundle));
  res.writeHead(200, { "content-type": "text/html; charset=utf-8" }).end('<!doctype html><meta name="viewport" content="width=device-width"><style>body{margin:24px;background:#fff}body.dark{background:#1f1e1d;color-scheme:dark}</style><body><script type="module" src="/host.js"></script>');
});
await new Promise((resolve) => host.listen(0, "127.0.0.1", resolve));
const address = `http://127.0.0.1:${host.address().port}/`;

const player = (name, goals, minutes, more) => ({ name, team: "Paris", page: `${SITE}/joueurs?id=p_${goals}`, matches: Math.ceil(minutes / 80), minutes, values: [goals], ...more });
const WHOLE = {
  scope: ["Champions League", "2025/2026"], round: "quarts", minutes: 34, isWhole: true, measures: [{ key: "goals", base: "total" }],
  rows: [player("Ousmane Dembélé", 6, 418), player("Harry Kane", 4, 360), player("Arda Güler", 3, 239), player("Kylian Mbappé", 2, 180), player("Kai Havertz", 2, 144), player("Luis Díaz", 2, 240), player("<img src=x onerror=alert(1)>", 1, 90, { page: "javascript:alert(1)" })],
};
const result = (chart) => ({ content: [{ type: "text", text: "{}" }], _meta: { "agonetic/chart": chart } });
const LIGHT = { theme: "light", locale: "fr-FR", displayMode: "inline" };

const browser = await chromium.launch();
const faults = [];
let failure = null;
try {
  const context = await browser.newContext({ viewport: { width: 760, height: 620 }, deviceScaleFactor: 2 });
  const tab = await context.newPage();
  tab.setDefaultTimeout(10_000);
  tab.on("pageerror", (error) => faults.push(error.message));
  tab.on("console", (message) => message.type() === "error" && !/favicon/.test(message.location().url) && faults.push(message.text()));
  await tab.goto(address);
  await tab.waitForFunction(() => window.isReady);
  const frame = tab.frameLocator("iframe");
  const show = async (given) => {
    await tab.evaluate((all) => window.show(all), given);
    if (given.result?._meta) await frame.locator("li").first().waitFor();
    await tab.mouse.move(1, 1);
    await tab.waitForTimeout(150);
  };
  const names = () => frame.locator(".name").allInnerTexts();
  const inside = (work) => tab.frames()[1].evaluate(work);

  await show({ result: real, context: LIGHT });
  const text = await frame.locator("figure").innerText();
  record("C1", "the server's own result is drawn: its title, its five first lines, its figures", /^Buts\n/.test(text) && text.includes("Ligue 1 · 2026/2027 · Agonetic Sport") && (await frame.locator("li").count()) === 5, text);
  const fit = await inside(() => ({ inner: innerHeight, content: document.documentElement.scrollHeight, wide: document.documentElement.scrollWidth <= innerWidth }));
  record("C2", "the frame takes the height of what it holds, without a scroll bar", fit.inner === fit.content && fit.wide, fit);
  await frame.getByRole("button", { name: "Voir plus" }).click();
  record("C3", "more lines on demand, and the frame follows", (await frame.locator("li").count()) === 15 && (await tab.evaluate(() => window.sizes.at(-1) > window.sizes.at(-2))), await tab.evaluate(() => window.sizes));

  const chances = {
    scope: ["Ligue 1", "2026/2027"], isWhole: true, measures: [{ key: "champion", unit: "percent" }],
    rows: [
      { name: "Paris", values: [99.98], before: [100] },
      { name: "Lyon", values: [0.02], before: [0] },
    ],
  };
  await show({ result: result(chances), context: LIGHT });
  const labels = (await frame.locator("li b").allInnerTexts()).map((value) => value.replace(/\s/g, ""));
  record("C15", "a small chance stays distinct from a zero and a near certainty from 100 percent", labels.includes("100,0%→>99,9%") && labels.includes("0,0%→<0,1%"), labels);
  for (const shifted of [true, false]) {
    if (!shifted) await show({ result: result({ ...chances, rows: chances.rows.map(({ name, values }) => ({ name, values })) }), context: LIGHT });
    for (const width of [320, 390, 560, 561, 760]) {
      await tab.setViewportSize({ width, height: 620 });
      const edges = await inside(() => [...document.querySelectorAll("li b")].map((node) =>
        node.getBoundingClientRect().right - node.closest("li").getBoundingClientRect().right));
      record("C15", `${shifted ? "forecast changes" : "forecasts"} fit at ${width}px`, edges.length === 2 && edges.every((past) => past <= 1), edges);
    }
  }

  await show({ result: result(WHOLE), context: LIGHT });
  await tab.screenshot({ path: path.join(OUT, "clair.png") });
  const before = await names();
  await frame.getByRole("button", { name: "Par 90 min" }).click();
  const after = await names();
  record("C4", "by 90 minutes, the order changes", before[1].startsWith("Harry Kane") && after[1].startsWith("Kai Havertz"), { before, after });
  await frame.locator('input[type="range"]').fill("200");
  const left = await names();
  record("C5", "the minutes raised, those who played less leave", left.length === 4 && !left.some((name) => /Havertz|Mbapp/.test(name)) && /200 minutes au moins/.test(await frame.locator("label").innerText()), left);
  await frame.locator("li").first().hover();
  const said = await frame.locator("li").first().locator(".more").evaluate((node) => [node.textContent, getComputedStyle(node).opacity]);
  record("C6", "a line pointed at says its other figures", said[0] === "6 matchs · 418 minutes · Total : 6" && said[1] === "1", said);
  const [bubble, slider] = await Promise.all([frame.locator("li").first().locator(".more").boundingBox(), frame.locator("label").boundingBox()]);
  record("C6", "and never over the slider", bubble.y >= slider.y + slider.height, { bubble, slider });
  await tab.screenshot({ path: path.join(OUT, "survol.png") });
  await frame.getByRole("link", { name: "Ousmane Dembélé" }).click();
  await tab.waitForFunction(() => window.opened.length === 1);
  record("C7", "a name asks the application to open the site's page, and the frame stays", (await tab.evaluate(() => window.opened[0])) === WHOLE.rows[0].page && tab.frames()[1].url() === `${address}view`, tab.frames()[1].url());

  await show({ result: result({ ...WHOLE, rows: WHOLE.rows.slice(4) }), context: { ...LIGHT, locale: "ru" } });
  const strange = await frame.locator("li").last().innerHTML();
  record("C8", "a name is text whatever it holds, and an address that is not the web's is no link", strange.includes("&lt;img") && !strange.includes("<a "), strange);
  record("C9", "in the person's language", /^Голы\n/.test(await frame.locator("figure").innerText()) && (await inside(() => document.documentElement.lang)) === "ru", await frame.locator("figcaption").innerText());

  const head = () => frame.locator("figcaption").innerText();
  await show({ result: compared, context: LIGHT });
  const duel = [await head()];
  await frame.getByRole("button", { name: "Précision" }).click();
  duel.push(await head());
  record("C14", "a comparison says what its figures are counted by, criterion by criterion, and over what", duel[0] === "Buts · Par 90 min\nAvant-centres · Top 7 Europe + UEFA · 2026/2027 · 450 minutes au moins · Agonetic Sport" && /^Précision[^·\n]*\n/.test(duel[1]), duel);
  await frame.locator("li").first().hover();
  const placed = await frame.locator("li").first().locator(".more").textContent();
  record("C14", "and the place of the line pointed at", /^Mieux que 90\s% des joueurs de son poste · /.test(placed), placed);
  await show({ result: club, context: LIGHT });
  const season = { head: await head(), names: await names() };
  record("C14", "a club beside its championship: by match, and the average is named", /^[^\n]+ · Par match\nLigue 1 · 2026\/2027 · Agonetic Sport$/.test(season.head) && season.names.some((name) => name.startsWith("Moyenne des clubs")), season);

  const ink = () => frame.locator("strong").evaluate((node) => getComputedStyle(node).color);
  await tab.evaluate(() => document.body.classList.add("dark"));
  await show({ result: result(WHOLE), context: { ...LIGHT, theme: "dark" } });
  const own = await ink();
  await tab.screenshot({ path: path.join(OUT, "sombre.png") });
  await tab.evaluate(() => window.bridge.setHostContext({ theme: "dark", locale: "fr-FR", styles: { variables: { "--color-text-primary": "light-dark(rgb(1, 2, 3), rgb(250, 249, 245))" } } }));
  await tab.waitForTimeout(150);
  record("C10", "dark with the application, then in its own colours", own === "rgb(248, 249, 251)" && (await ink()) === "rgb(250, 249, 245)", [own, await ink()]);

  await tab.evaluate(() => document.body.classList.remove("dark"));
  for (const [what, nothing] of [["no chart", { content: [{ type: "text", text: "{}" }] }], ["an error", { content: [], isError: true }]]) {
    await show({ result: nothing, context: LIGHT });
    record("C11", `${what}: the frame takes no room`, (await tab.evaluate(() => window.sizes.at(-1))) === 0, await tab.evaluate(() => window.sizes));
  }

  await tab.setViewportSize({ width: 368, height: 700 });
  await show({ result: result(WHOLE), context: LIGHT });
  await tab.screenshot({ path: path.join(OUT, "telephone.png") });
  const narrow = await inside(() => [document.documentElement.scrollWidth, innerWidth]);
  record("C12", "at 320 pixels nothing is cut", narrow[0] <= narrow[1] && narrow[1] === 320, narrow);
  if (process.argv[3]) {
    const chart = JSON.parse(readFileSync(process.argv[3], "utf8"));
    for (const [name, theme] of [["donnees-clair", "light"], ["donnees-sombre", "dark"]]) {
      await tab.setViewportSize({ width: 760, height: 420 });
      await tab.evaluate((dark) => document.body.classList.toggle("dark", dark), theme === "dark");
      await show({ result: result(chart), context: { ...LIGHT, theme } });
      await tab.screenshot({ path: path.join(OUT, `${name}.png`) });
    }
  }
  record("C13", "no fault, and nothing the policy had to stop", faults.length === 0, faults);
} catch (error) {
  failure = error;
  console.log(error);
} finally {
  await browser.close();
  host.closeAllConnections();
  host.close();
}
writeFileSync(path.join(OUT, "mcp-chart.json"), JSON.stringify({ steps, failure: failure && String(failure) }, null, 2));
const bad = steps.filter((step) => !step.ok).length;
console.log(`${steps.length - bad} ok, ${bad} not ok${failure ? ", stopped before the end" : ""}`);
process.exit(bad || failure ? 1 : 0);
