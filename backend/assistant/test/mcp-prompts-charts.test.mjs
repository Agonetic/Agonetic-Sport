// What the MCP server gives beside its tools: questions ready to pick, and a read's chart drawn in the conversation (MCP
// Apps, the 2026-01-26 specification). Failure modes: FAILURE_MODES.md, section 5 (M25 to M36). The chart itself, in a
// browser and in the host's own bridge: tests/e2e/accounts/plugin.e2e.mjs.
import { after, test } from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { Client, StreamableHTTPClientTransport } from "@modelcontextprotocol/client";
import { createKey } from "../../account/src/keys.mjs";
import { createKeyring } from "../../account/src/pass.mjs";
import { createApi } from "../src/tools/api.mjs";
import { TOOLS } from "../src/tools/index.mjs";
import { METRICS } from "../src/tools/players.mjs";
import { CHART_VIEW } from "../src/mcp/chart-view.mjs";
import { ROLE_LABEL } from "../../api/src/routes/rankings.mjs";
import { CHART_MIME, CHART_URI } from "../src/mcp/charts.mjs";
import { PROMPTS } from "../src/mcp/prompts.mjs";
import { createMcp } from "../src/mcp/server.mjs";
import { fakeApi } from "./fixtures/api.mjs";
import { ADDRESS, fakeStore, listen, NOW, SITE } from "./mcp-support.mjs";

const KEY = createKey().text;
const open = [];
after(() => Promise.all(open.map((close) => close())));

async function setup({ level = 3 } = {}) {
  const logs = [];
  const store = fakeStore({ keys: [{ text: KEY, accountId: "acc-key" }], accounts: { "acc-key": level } });
  const api = createApi({ origin: "https://read.test", keyring: createKeyring({ current: "p1", keys: { p1: Buffer.alloc(32, 7) } }), fetch: fakeApi().fetch, clock: () => NOW });
  const server = await listen(createMcp({ store, api, siteOrigin: SITE, address: ADDRESS, clock: () => NOW, log: (line) => logs.push(JSON.parse(line)) }));
  const client = new Client({ name: "test", version: "1" }, { versionNegotiation: { mode: "auto" }, logger: {} });
  await client.connect(new StreamableHTTPClientTransport(server.url, { requestInit: { headers: { authorization: `Bearer ${KEY}` } } }));
  open.push(server.close, () => client.close());
  return { client, store, logs };
}

test("M25 the questions ready to pick: named, filled in or not, and free", async () => {
  const { client, store, logs } = await setup();
  const { prompts } = await client.listPrompts();
  assert.deepEqual(prompts.map((one) => one.name), Object.keys(PROMPTS));
  for (const one of prompts) {
    assert.ok(one.title && one.description, one.name);
    assert.ok((one.arguments ?? []).every((given) => given.description), one.name);
  }
  const ask = async (name, given) => {
    const { messages } = await client.getPrompt({ name, ...(given && { arguments: given }) });
    assert.equal(messages.length, 1);
    assert.equal(messages[0].role, "user");
    return messages[0].content.text;
  };
  assert.match(await ask("preparer_match"), /ce soir/);
  assert.match(await ask("preparer_match", { match: "Paris - Lille" }), /Paris - Lille/);
  assert.doesNotMatch(await ask("preparer_match", { match: "Paris - Lille" }), /ce soir/);
  assert.match(await ask("comparer_joueurs", { joueur_1: "Ousmane Dembélé", joueur_2: "Bukayo Saka" }), /Ousmane Dembélé.+Bukayo Saka/s);
  await assert.rejects(client.getPrompt({ name: "comparer_joueurs", arguments: { joueur_1: "Ousmane Dembélé" } }));
  await assert.rejects(client.getPrompt({ name: "point_equipe", arguments: { equipe: "x".repeat(101) } }));
  assert.equal(store.calls.reduce((n, c) => n + c.calls, 0), 0, "nothing counted");
  // What was filled in is the person's own text (M13).
  assert.ok(logs.some((line) => line.rpc === "prompts/get") && !JSON.stringify(logs).includes("Dembélé"));
});

test("M26 a question names tools that exist, and asks for neither a bet nor a plan", () => {
  const filled = { match: "Paris - Lille", joueur_1: "A", joueur_2: "B", equipe: "Paris", competition: "Ligue 1", statistique: "buts" };
  for (const [name, prompt] of Object.entries(PROMPTS))
    for (const given of [{}, filled]) {
      const text = prompt.ask(given);
      for (const [tool] of text.matchAll(/\b[a-z]+_[a-z_]+\b/g)) assert.ok(Object.hasOwn(TOOLS, tool), `${name}: ${tool}`);
      assert.doesNotMatch(`${prompt.title} ${prompt.description} ${text}`, /\bpari(s|er)?\b(?! -)|cote|mise\b|offre/, name);
      assert.doesNotMatch(text, /undefined|null/, name);
    }
});

test("M27 a read that can be drawn comes with its chart, out of the model's reading", async () => {
  const { client } = await setup();
  const { tools } = await client.listTools();
  const drawn = tools.filter((tool) => tool._meta?.ui).map((tool) => tool.name);
  assert.deepEqual(drawn, Object.keys(TOOLS).filter((name) => TOOLS[name].isDrawable));
  for (const tool of tools.filter((one) => one._meta)) assert.deepEqual([tool._meta.ui, tool._meta["ui/resourceUri"]], [{ resourceUri: CHART_URI }, CHART_URI]);

  const out = await client.callTool({ name: "meilleurs_joueurs", arguments: { statistique: "buts", competitions: ["Ligue 1"], limite: 5 } });
  assert.deepEqual([out._meta.ui, out._meta["ui/resourceUri"]], [{ resourceUri: CHART_URI }, CHART_URI]);
  const chart = out._meta["agonetic/chart"];
  assert.equal(chart.rows.length, 100);
  assert.deepEqual(chart.measures, [{ key: "goals", base: "total" }]);
  assert.ok(chart.rows.every((row) => row.page.startsWith(`${SITE}/`)));
  // The model reads the five lines it asked for, once.
  assert.equal(JSON.parse(out.content[0].text).joueurs.length, 5);
  assert.deepEqual([out.content.length, out.structuredContent], [1, undefined]);

  for (const [name, input] of [["meilleurs_joueurs", { statistique: "forme" }], ["meilleurs_joueurs", { statistique: "buts", page: 2 }], ["meilleurs_joueurs", { statistique: "buts", club: "Nulle part" }], ["classement", { competition: "Ligue 1" }]])
    assert.equal((await client.callTool({ name, arguments: input }))._meta?.["agonetic/chart"], undefined, `${name} ${JSON.stringify(input)}`);
});

test("M28 a figure outside the account's plan is in no chart", async () => {
  const { client } = await setup({ level: 1 });
  const out = await client.callTool({ name: "prevision_saison", arguments: { competition: "Ligue 1" } });
  assert.ok(!out.isError);
  assert.equal(out._meta?.["agonetic/chart"], undefined);
});

test("M29 the page of the charts reaches nothing outside itself, at its address of today and at an older one", async () => {
  const { client, store } = await setup();
  assert.match(CHART_URI, /^ui:\/\/agonetic-sport\/chart-[0-9a-f]{8}\.html$/);
  assert.ok(CHART_URI.includes(createHash("sha256").update(CHART_VIEW).digest("hex").slice(0, 8)), "a page changed has another address: the applications keep the page of an address");
  for (const uri of [CHART_URI, "ui://agonetic-sport/chart-00000000.html"]) {
    const { contents } = await client.readResource({ uri });
    assert.equal(contents.length, 1);
    assert.deepEqual([contents[0].uri, contents[0].mimeType, contents[0].text], [uri, CHART_MIME, CHART_VIEW]);
    const { ui } = contents[0]._meta;
    assert.deepEqual(ui, { csp: {}, prefersBorder: false });
    assert.equal(contents[0]._meta["openai/widgetDomain"], SITE);
    assert.deepEqual(contents[0]._meta["openai/widgetCSP"].redirect_domains, [SITE]);
  }
  await assert.rejects(client.readResource({ uri: "ui://agonetic-sport/other.html" }));
  await assert.rejects(client.readResource({ uri: "file:///etc/passwd" }));
  assert.equal(store.calls.reduce((n, c) => n + c.calls, 0), 0, "nothing counted");
  assert.match(CHART_VIEW, /^<!doctype html>/);
  assert.doesNotMatch(CHART_VIEW, /https?:\/\/|\bsrc=|@import|url\(|innerHTML|\beval\b|fetch\(|localStorage/);
});

test("M33 the server says that it draws, and its list names the page of the charts, today's alone", async () => {
  const { client, store } = await setup();
  assert.deepEqual(client.getServerCapabilities().extensions, { "io.modelcontextprotocol/ui": {} });
  const { resources } = await client.listResources();
  assert.deepEqual(resources.map(({ uri, mimeType }) => [uri, mimeType]), [[CHART_URI, CHART_MIME]]);
  assert.deepEqual(resources[0]._meta.ui, { csp: {}, prefersBorder: false });
  // Whatever a tool or a result names can be read.
  const { tools } = await client.listTools();
  for (const { _meta } of tools.filter((tool) => tool._meta?.ui)) assert.equal(_meta.ui.resourceUri, resources[0].uri);
  assert.equal(store.calls.reduce((n, c) => n + c.calls, 0), 0, "nothing counted");
});

test("M34 the server carries our logo, in the form Claude reads", async () => {
  const { client } = await setup();
  const { icons, ...card } = client.getServerVersion();
  assert.equal(icons.length, 1);
  const [, png] = /^data:image\/png;base64,([A-Za-z0-9+/]+=*)$/.exec(icons[0].src);
  const bytes = Buffer.from(png, "base64");
  assert.deepEqual([bytes.toString("latin1", 1, 4), bytes.readUInt32BE(16), bytes.readUInt32BE(20)], ["PNG", 128, 128]);
  assert.deepEqual([icons[0].mimeType, icons[0].sizes], ["image/png", ["128x128"]]);
  assert.ok(bytes.length < 10_000);
  // Past about 16,000 characters Claude drops the whole card, name included.
  assert.ok(JSON.stringify({ ...card, icons }).length < 8_000);
});

test("M30 every statistic a chart can hold has its name in the 8 languages", () => {
  const texts = JSON.parse(/const TEXTS = (\{.*\});/.exec(CHART_VIEW)[1]);
  assert.deepEqual(Object.keys(texts).sort(), ["de", "en", "es", "fr", "it", "nl", "pt", "ru"]);
  const keys = [...Object.values(METRICS).filter((key) => key !== "finishingDelta"), "champion", "podium", "projectedPoints", "win", "final", "sf"];
  for (const [lang, { measures }] of Object.entries(texts)) for (const key of keys) assert.ok(measures[key], `${lang} ${key}`);
});

test("M36 what a comparison is counted by, over what and among whom, in the 8 languages", () => {
  for (const [lang, { bases, europe, roles, comparison }] of Object.entries(JSON.parse(/const TEXTS = (\{.*\});/.exec(CHART_VIEW)[1]))) {
    for (const role of Object.keys(ROLE_LABEL)) assert.ok(roles[role], `${lang} ${role}`);
    for (const said of [bases.per90, bases.perMatch, europe, comparison.reference, comparison.clubs.average]) assert.ok(said, lang);
    for (const { better } of [comparison, comparison.clubs]) assert.ok(better.includes("{share}"), lang);
  }
});
