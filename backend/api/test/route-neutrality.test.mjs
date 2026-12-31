// Mechanical guard (MC-05 / dot_claude MC-03): enforces public Read API and Live API
// provider neutrality — no public URL route path literal, route regex, or query parameter
// name may expose upstream data-provider branding.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const API_SRC = path.resolve(HERE, "../src");
const ROUTES_DIR = path.join(API_SRC, "routes");

const FORBIDDEN_PROVIDERS = [
  "pitchapi",
  "opta",
  "panna",
  "pannadata",
  "transfermarkt",
  "thesports",
  "sportscore",
  "openfootball",
  "openligadb",
  "wikidata",
  "sportsapi",
  "fbref",
  "understat",
];

const PROVIDER_RE = new RegExp(`(${FORBIDDEN_PROVIDERS.join("|")})`, "i");

function stripComments(source) {
  return source
    .replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, " "))
    .replace(/(^|[^:\\"'`])\/\/[^\n]*/g, "$1");
}

function lineOf(source, index) {
  return source.slice(0, index).split("\n").length;
}

function targetFiles() {
  const routes = fs
    .readdirSync(ROUTES_DIR)
    .filter((name) => name.endsWith(".mjs"))
    .sort()
    .map((name) => path.join(ROUTES_DIR, name));
  return [...routes, path.join(API_SRC, "route-family.mjs"), path.join(API_SRC, "live.mjs")];
}

// Slashes inside a character class or after an escape do not end the regex.
const pathRegexRe = /\/\^\\\/(?:api|live)\\\/(?:\\.|[^/\\[\n]|\[(?:\\.|[^\]\\\n])*\])*\//g;

test("MC-05: route regex checks include nested segments and stop at the end of the regex", () => {
  const source = String.raw`
    /^\/api\/opta\/clubs$/;
    /^\/api\/clubs\/opta\//;
    /^\/live\/matches\/([^/]+)\/opta$/;
    /^\/api\/clubs\/facts$/.test(opta);
  `;
  const routes = stripComments(source).match(pathRegexRe);
  assert.deepEqual(routes.map((route) => PROVIDER_RE.test(route)), [true, true, true, false]);
});

test("MC-05a: public Read API and Live API route paths never contain upstream provider names", () => {
  const files = targetFiles();
  assert.ok(files.length >= 20, `expected >= 20 route/API files, found ${files.length}`);

  const routePaths = new Set();
  const violations = [];

  // String/template route path literals: "/api/...", '/live/...'
  const pathLiteralRe = /["'`]((?:\/(?:api|live)\/[A-Za-z0-9_./:${}-]*))["'`]/g;

  for (const file of files) {
    const rel = path.relative(API_SRC, file).split(path.sep).join("/");
    const cleaned = stripComments(fs.readFileSync(file, "utf8"));

    for (const match of cleaned.matchAll(pathLiteralRe)) {
      const value = match[1];
      routePaths.add(value);
      const hit = value.match(PROVIDER_RE);
      if (hit) {
        violations.push(`${rel}:${lineOf(cleaned, match.index)} route literal "${value}" exposes provider "${hit[1]}"`);
      }
    }

    for (const match of cleaned.matchAll(pathRegexRe)) {
      const value = match[0];
      routePaths.add(value);
      const hit = value.match(PROVIDER_RE);
      if (hit) {
        violations.push(`${rel}:${lineOf(cleaned, match.index)} route regex ${value} exposes provider "${hit[1]}"`);
      }
    }
  }

  assert.ok(routePaths.size >= 30, `expected >= 30 extracted route paths, found ${routePaths.size}`);
  assert.deepEqual(violations, [], `Provider-branded public API routes found:\n${violations.join("\n")}`);
});

function* queryParameters(source) {
  const qparamRe = /\b(?:params|searchParams|query)\.(?:get|getAll|has)\(\s*["']([^"']+)["']\s*\)/g;
  for (const match of source.matchAll(qparamRe)) yield { key: match[1], index: match.index };

  // validate() derives parameter names from inline specs or support.mjs's SPEC map.
  for (const spec of source.matchAll(/\b(?:validate\([^,\n]+,\s*|const SPEC\s*=\s*)\{[^;]*\}/g)) {
    for (const prop of spec[0].matchAll(/[,{]\s*["']?([a-zA-Z_$][\w$-]*)["']?\s*(?=:(?!\s*\{)|[,}])/dg)) {
      yield { key: prop[1], index: spec.index + prop.indices[1][0] };
    }
  }
  // A single call can select among several lists or spread one into another.
  for (const call of source.matchAll(/\bvalidateParams\(\s*[\w.]+\s*,([^;]*)\)/dg)) {
    for (const name of call[1].matchAll(/[\[,]\s*["']([^"']+)["'](?=\s*[,\]])/dg)) {
      yield { key: name[1], index: call.indices[1][0] + name.indices[1][0] };
    }
  }
}

test("MC-05: query checks cover getters and validation keys, excluding validation values", () => {
  const source = `
    params.get("optaId");
    validate(p, { year: /^\\d{4}$/, opta: TEAM });
    validate(params, { "opta-team": TEAM, club: opta, optaName });
    const SPEC = { stadium: { optaClub: TEAM } };
    validateParams(p, ["optaLeague", "season"]);
  `;
  const keys = [...queryParameters(stripComments(source))].map(({ key }) => key);
  assert.deepEqual(keys, ["optaId", "year", "opta", "opta-team", "club", "optaName", "optaClub", "optaLeague", "season"]);
});

test("MC-05: conditional validation checks every list, including nested spreads, but skips the condition", () => {
  const source = `
    validateParams(params, matches ? ["season", "optaMatch"] : summary ? ["optaSummary"] : ["optaClub"]);
    validateParams(params, suffix === "/opta" ? ["frame"] : suffix === "/preview" ? ["optaDepth"] : []);
    validateParams(params, ["league", ...(personal ? ["teams", "optaPlayers"] : ["optaVersion"])]);
    validateParams(
      params,
      kind === "opta" ? ["page"] : [actorKey, "optaLimit"],
    );
  `;
  const hits = [...queryParameters(source)].filter(({ key }) => PROVIDER_RE.test(key));
  assert.deepEqual(hits.map(({ key, index }) => [key, lineOf(source, index)]), [
    ["optaMatch", 2], ["optaSummary", 2], ["optaClub", 2], ["optaDepth", 3],
    ["optaPlayers", 4], ["optaVersion", 4], ["optaLimit", 7],
  ]);
});

test("MC-05b: public Read API and Live API query parameter keys never contain upstream provider names", () => {
  const files = targetFiles();
  const paramKeys = new Set();
  const violations = [];

  for (const file of files) {
    const rel = path.relative(API_SRC, file).split(path.sep).join("/");
    const cleaned = stripComments(fs.readFileSync(file, "utf8"));

    for (const { key, index } of queryParameters(cleaned)) {
      paramKeys.add(key);
      const hit = key.match(PROVIDER_RE);
      if (hit) {
        violations.push(`${rel}:${lineOf(cleaned, index)} query parameter "${key}" exposes provider "${hit[1]}"`);
      }
    }
  }

  assert.ok(paramKeys.size >= 20, `expected >= 20 extracted query parameters, found ${paramKeys.size}`);
  assert.deepEqual(violations, [], `Provider-branded query parameters found:\n${violations.join("\n")}`);
});
