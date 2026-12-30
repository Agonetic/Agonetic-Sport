// The plugins for Claude, ChatGPT and Google's applications (plugins/README.md): manifests that cannot drift from one
// another, from the server they open, or from what each store takes.
//  Z1 one name, one version, one description, one address: the server's, as the site gives it.
//  Z2 the tools the skill and the review cases name are the server's, all twelve in the skill.
//  Z3 the stores' limits: lengths, prompts, cases, a square icon, a README and a licence.
//  Z4 no key, no header, no program, and no word on a paid plan.
//  Z5 every page a manifest gives exists on the site.
//  Z6 each archive holds its own manifest and server alone, and names files that exist.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { PACKS } from "../plugins/pack.mjs";

const ROOT = new URL("../plugins/agonetic-sport/", import.meta.url);
const read = (path) => fs.readFileSync(new URL(path, ROOT), "utf8");
const json = (path) => JSON.parse(read(path));
const site = (path) => fs.readFileSync(new URL(`../dashboard/frontend/${path}`, import.meta.url), "utf8");
const MANIFESTS = [".claude-plugin/plugin.json", ".antigravity-plugin/plugin.json", "gemini-extension.json", "plugin.json"].map(json);
const [claude, antigravity, gemini, chatgpt] = MANIFESTS;
const listing = chatgpt.extensions["com.openai"];
const FILES = fs.readdirSync(ROOT, { recursive: true, withFileTypes: true }).filter((entry) => entry.isFile()).map((entry) => `${entry.parentPath}/${entry.name}`);

test("Z1 one name, one version, one description, one address", () => {
  for (const key of ["name", "version", "description"]) assert.equal(new Set(MANIFESTS.map((one) => one[key])).size, 1, key);
  assert.match(claude.name, /^[a-z0-9]+(-[a-z0-9]+)*$/);
  for (const name of [claude.displayName, antigravity.displayName, listing.interface.displayName]) assert.equal(name, "Agonetic Sport");
  const server = (config) => config.mcpServers["agonetic-sport"];
  const addresses = [server(json(".mcp.json")).url, server(json("mcp.json")).url, server(json("mcp_config.json")).url, server(gemini).httpUrl];
  const [, origin] = /SITE_URL\s*=\s*["`]([^"`]+)/.exec(site("src/brand-config.js"));
  assert.deepEqual(addresses, Array(4).fill(`${origin}/mcp`));
  assert.deepEqual([server(json(".mcp.json")).type, server(json("mcp.json")).type], ["http", "streamable-http"]);
});

test("Z2 the tools named are the server's", async (t) => {
  const { TOOLS } = await import("../backend/assistant/src/tools/index.mjs").catch((error) => {
    if (error.code === "ERR_MODULE_NOT_FOUND") return {};
    throw error;
  });
  if (!TOOLS) return t.skip("needs npm ci in backend/assistant");
  const named = [...read("skills/football-data/SKILL.md").matchAll(/^\|.*?\| `(\w+)`/gm)].map((found) => found[1]);
  assert.deepEqual(named.sort(), Object.keys(TOOLS).sort());
  for (const { tools_triggered: tools } of listing.review.test_cases.positive) for (const tool of tools) assert.ok(Object.hasOwn(TOOLS, tool), tool);
});

test("Z3 the stores' limits", () => {
  const { displayName, shortDescription, longDescription, developerName, capabilities, defaultPrompt } = listing.interface;
  assert.ok(displayName.length <= 30 && shortDescription.length <= 30 && longDescription.length <= 4000 && developerName.length <= 80);
  assert.ok(capabilities.length <= 20 && capabilities.every((one) => one.length <= 120));
  for (const prompts of [defaultPrompt, antigravity.suggestedPrompts]) assert.ok(prompts.length <= 3 && new Set(prompts).size === prompts.length && prompts.every((one) => one.length <= 128));
  for (const { subtitle, description } of Object.values(listing.publication.translations)) assert.ok(subtitle.length <= 30 && description.length <= 4000);
  const { positive, negative } = listing.review.test_cases;
  assert.deepEqual([positive.length, negative.length], [5, 3]);
  for (const one of positive) assert.ok(one.description && one.prompt && one.tools_triggered.length && one.expected_behavior);
  for (const one of negative) assert.ok(one.description && one.prompt);
  assert.ok(claude.description.length >= 120 && claude.description.length <= 160);
  // A PNG says its size in its first chunk.
  const icon = fs.readFileSync(new URL("assets/icon.png", ROOT));
  assert.equal(icon.toString("latin1", 1, 4), "PNG");
  assert.deepEqual([icon.readUInt32BE(16), icon.readUInt32BE(20)], [512, 512]);
  assert.ok(read("README.md").split(/\s+/).length > 40 && read("LICENSE").startsWith("MIT License"));
  assert.match(read("skills/football-data/SKILL.md"), /^---\nname: football-data\ndescription: \S.*\n---\n/);
});

test("Z4 no key, no header, no program, no paid plan", () => {
  for (const file of FILES.filter((name) => !name.endsWith(".png"))) {
    const text = fs.readFileSync(file, "utf8");
    assert.doesNotMatch(text, /agonetic_[0-9a-f]{6}|"headers"|Bearer|"command"|client_secret|sk-/i, file);
    assert.doesNotMatch(text, /\bPlus\b|\bPro\b|\/offres|subscri|upgrade|€|\$\d/i, file);
  }
});

test("Z5 the pages the manifests give exist", () => {
  const { websiteURL, supportURL, privacyPolicyURL, termsOfServiceURL } = listing.interface;
  const routes = site("proxy.js");
  for (const address of [websiteURL, supportURL, privacyPolicyURL, termsOfServiceURL, claude.homepage, claude.privacyPolicyUrl, antigravity.homepage]) {
    const { origin, pathname } = new URL(address);
    assert.equal(origin, "https://app.agonetic.com");
    assert.ok(routes.includes(`"${pathname}"`), address);
  }
});

test("Z6 each archive holds its own manifest alone", () => {
  for (const [store, files] of Object.entries(PACKS)) for (const file of files) assert.ok(fs.existsSync(new URL(file, ROOT)), `${store} ${file}`);
  assert.ok(!PACKS.claude.includes("plugin.json") && !PACKS.chatgpt.includes(".claude-plugin") && !PACKS.antigravity.includes("mcp.json"));
});
