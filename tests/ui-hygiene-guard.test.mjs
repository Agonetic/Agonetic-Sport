// Keep provider names and source labels out of the visible UI, except on the legal licences page.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { requireLocal as requireDashboard, root as REPO_ROOT } from "./support/compile.mjs";

const FRONTEND_SRC = path.join(REPO_ROOT, "dashboard/frontend/src");
const FRONTEND_APP = path.join(REPO_ROOT, "dashboard/frontend/app");

const babel = requireDashboard("next/dist/compiled/babel/core");

// Only the legal terms / licences page may name upstream data providers in visible UI copy.
const LEGAL_LICENCE_FILES = new Set([
  "dashboard/frontend/src/content/legal-terms.jsx",
]);

const PROVIDER_PATTERN =
  "\\b(pitchapi|pannadata|thesports|sportscore|openfootball|openligadb|transfermarkt|understat|fbref|opta|wikidata|sportsapi)\\b";
const PROVIDER_WORD_RE = new RegExp(PROVIDER_PATTERN, "i");
const PROVIDER_WORD_GLOBAL_RE = new RegExp(PROVIDER_PATTERN, "gi");

const UI_TEXT_ATTRS = new Set(["title", "aria-label", "placeholder", "alt"]);

function walkFiles(dir, extRe, out = []) {
  if (!fs.existsSync(dir)) return out;
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      walkFiles(full, extRe, out);
    } else if (entry.isFile() && extRe.test(entry.name)) {
      out.push(full);
    }
  }
  return out;
}

function stripComments(source) {
  return source
    .replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, " "))
    .replace(/(^|[^:\\"'`])\/\/[^\n]*/g, "$1");
}

function relPath(absPath) {
  return path.relative(REPO_ROOT, absPath).split(path.sep).join("/");
}

function lineOf(source, index) {
  return source.slice(0, index).split("\n").length;
}

function walkAst(node, visit) {
  if (!node || typeof node !== "object") return;
  visit(node);
  for (const key of Object.keys(node)) {
    if (key === "loc" || key === "start" || key === "end" || key === "tokens" || key === "comments") continue;
    const child = node[key];
    if (Array.isArray(child)) {
      for (const item of child) walkAst(item, visit);
    } else if (child && typeof child === "object" && typeof child.type === "string") {
      walkAst(child, visit);
    }
  }
}

function checkVisibleText(violations, rel, line, kind, text) {
  const trimmed = text.trim();
  if (!trimmed) return;
  if (/\bSource\s*:/.test(trimmed)) {
    violations.push(`${rel}:${line} ${kind} contains 'Source :': ${trimmed.slice(0, 80)}`);
  }
  const prov = trimmed.match(PROVIDER_WORD_RE);
  if (prov) {
    violations.push(`${rel}:${line} ${kind} mentions provider '${prov[0]}': ${trimmed.slice(0, 80)}`);
  }
}

const CODE_FILES = [
  ...walkFiles(FRONTEND_SRC, /\.(js|jsx)$/),
  ...walkFiles(FRONTEND_APP, /\.(js|jsx)$/),
].sort();

const I18N_FILES = walkFiles(path.join(FRONTEND_SRC, "i18n"), /\.(js|jsx|json)$/).sort();

test("UI-HYGIENE-2: no visible 'Source :' labels or provider names in i18n dictionaries", () => {
  assert.ok(I18N_FILES.length >= 10, `expected >= 10 i18n files, found ${I18N_FILES.length}`);
  const violations = [];
  for (const file of I18N_FILES) {
    const rel = relPath(file);
    const raw = fs.readFileSync(file, "utf8");
    const cleaned = file.endsWith(".json") ? raw : stripComments(raw);
    for (const match of cleaned.matchAll(/\bSource\s*:/g)) {
      violations.push(`${rel}:${lineOf(cleaned, match.index)} contains visible 'Source :' label`);
    }
    for (const match of cleaned.matchAll(PROVIDER_WORD_GLOBAL_RE)) {
      violations.push(`${rel}:${lineOf(cleaned, match.index)} mentions upstream provider '${match[0]}'`);
    }
  }
  assert.deepEqual(violations, [], `i18n source-mention leaks:\n${violations.join("\n")}`);
});

function scanVisibleJsx(violations, file, raw) {
  const rel = relPath(file);
  const ast = babel.parseSync(raw, {
    filename: file,
    parserOpts: { sourceType: "module", plugins: ["jsx"] },
    babelrc: false,
    configFile: false,
  });

  function inspect(value, kind) {
    const literal = value?.type === "JSXExpressionContainer" ? value.expression : value;
    if (literal?.type === "StringLiteral") {
      checkVisibleText(violations, rel, literal.loc?.start.line ?? 0, kind ?? "JSX child string", literal.value);
    } else if (literal?.type === "TemplateLiteral") {
      for (const q of literal.quasis) {
        checkVisibleText(violations, rel, q.loc?.start.line ?? 0, kind ?? "JSX child template", q.value.cooked ?? q.value.raw);
      }
    }
  }

  walkAst(ast, (node) => {
    if (node.type === "JSXText") {
      checkVisibleText(violations, rel, node.loc?.start.line ?? 0, "JSX text", node.value);
    } else if (node.type === "JSXAttribute" && node.name?.type === "JSXIdentifier" && UI_TEXT_ATTRS.has(node.name.name)) {
      inspect(node.value, `JSX ${node.name.name}`);
    } else if (node.type === "JSXElement" || node.type === "JSXFragment") {
      for (const child of node.children) inspect(child);
    }
  });
}

test("the wording guard inspects literal parts of visible JSX attributes and children", () => {
  const violations = [];
  scanVisibleJsx(violations, path.join(FRONTEND_SRC, "sample.jsx"), [
    '<div data-id="opta" title={`Source : ${name}`}>',
    '  <span>{`Value for ${name} (Opta)`}</span>',
    '  <>{`Source : ${name}`}</>',
    '  <p>{"FBref"}</p>',
    '  <img alt="Wikidata" />',
    '</div>',
  ].join("\n"));
  assert.deepEqual(violations, [
    "dashboard/frontend/src/sample.jsx:1 JSX title contains 'Source :': Source :",
    "dashboard/frontend/src/sample.jsx:2 JSX child template mentions provider 'Opta': (Opta)",
    "dashboard/frontend/src/sample.jsx:3 JSX child template contains 'Source :': Source :",
    "dashboard/frontend/src/sample.jsx:4 JSX child string mentions provider 'FBref': FBref",
    "dashboard/frontend/src/sample.jsx:5 JSX alt mentions provider 'Wikidata': Wikidata",
  ]);
});

test("UI-HYGIENE-3: no visible 'Source :' labels or provider names in JSX text/attributes outside legal licences", () => {
  const uiFiles = CODE_FILES.filter((file) => {
    const rel = relPath(file);
    if (LEGAL_LICENCE_FILES.has(rel)) return false;
    return (
      rel.startsWith("dashboard/frontend/src/components/") ||
      rel.startsWith("dashboard/frontend/src/views/") ||
      rel.startsWith("dashboard/frontend/src/content/") ||
      rel.startsWith("dashboard/frontend/app/")
    );
  });
  assert.ok(uiFiles.length >= 40, `expected >= 40 UI component/view/app files, found ${uiFiles.length}`);

  const violations = [];
  for (const file of uiFiles) {
    scanVisibleJsx(violations, file, fs.readFileSync(file, "utf8"));
  }

  assert.deepEqual(violations, [], `Visible UI provider/source leaks:\n${violations.join("\n")}`);
});
