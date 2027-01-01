// Render the archived header with the same JSX compiler as the site's render tests.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import vm from "node:vm";
import { compileSource } from "../../../../tests/support/compile.mjs";

const local = createRequire(
  new URL("../../../../dashboard/package.json", import.meta.url),
);
const React = local("react");
const { renderToStaticMarkup } = local("react-dom/server");

function component(file, lang) {
  const code = compileSource(readFileSync(file, "utf8"), file);
  const exports = {};
  const load = createRequire(file);
  function resolve(name) {
    if (name === "react") return React;
    if (name.endsWith(".jsx")) return component(load.resolve(name), lang);
    const service = load(name);
    if (name.endsWith("/i18n.js")) {
      return { ...service, t: (key, locale = lang) => service.t(key, locale) };
    }
    return service;
  }
  vm.runInNewContext(code, { exports, require: resolve, React, Date });
  return exports;
}

const match = {
  kickoff: "2026-12-27T20:00:00Z",
  home: { id: 1, name: "Home" },
  away: { id: 2, name: "Away" },
};
const file = path.resolve("dashboard/frontend/src/components/MatchHeader.jsx");
for (const lang of ["fr", "en"]) {
  const { MatchHeader } = component(file, lang);
  function visible(minutes) {
    Date.now = () => Date.parse(match.kickoff) - minutes * 60_000;
    return renderToStaticMarkup(
      React.createElement(MatchHeader, { match, lang }),
    )
      .replace(/<[^>]+>/g, " ")
      .replace(/\s+/g, " ");
  }
  const prefix = lang === "fr" ? "dans" : "in";
  assert.ok(
    visible(3120).includes(prefix + (lang === "fr" ? " 2 j 4 h" : " 2 d 4 h")),
  );
  assert.ok(visible(192).includes(prefix + " 3 h 12"));
  assert.ok(visible(8).includes(prefix + " 8 min"));
  for (const minutes of [0, -1])
    assert.doesNotMatch(visible(minutes), /\b(?:dans|in)\s+\d/i);
}
