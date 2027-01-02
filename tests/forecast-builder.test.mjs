// Run the actual CLI against temporary output and a provider with no network access.
import test from "node:test";
import assert from "node:assert/strict";
import { copyFileSync, mkdirSync, mkdtempDisposableSync, readFileSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { spawnSync } from "node:child_process";
import { readRecord, trackTable } from "../dashboard/frontend/src/services/forecast-record.js";

function build(t, scenario) {
  const local = mkdtempDisposableSync(resolve(tmpdir(), "forecast-sample-"));
  t.after(() => local.remove());
  const file = (name) => resolve(local.path, name);
  mkdirSync(file("scripts"));
  mkdirSync(file("frontend/public/data"), { recursive: true });
  symlinkSync(fileURLToPath(new URL("../dashboard/shared", import.meta.url)), file("shared"));
  symlinkSync(fileURLToPath(new URL("../dashboard/frontend/src", import.meta.url)), file("frontend/src"));
  copyFileSync(new URL("../dashboard/scripts/build-forecast-record.mjs", import.meta.url), file("scripts/build-forecast-record.mjs"));
  const out = (key) => file("frontend/public/data/forecast-" + key + ".json");
  for (const key of ["record", "track"]) writeFileSync(out(key), JSON.stringify({ lastComplete: key }));
  writeFileSync(file("held.json"), JSON.stringify({ held: { p: [0.2, 0.3, 0.5], v: "v1" } }));
  const stub = `
    import { appendFileSync } from "node:fs";
    const scenario = ${JSON.stringify(scenario)};
    const RealDate = Date;
    globalThis.Date = class extends RealDate {
      constructor(...args) { super(...(args.length ? args : ["2031-09-11T00:00:00Z"])); }
      static now() { return new Date().getTime(); }
    };
    const fixtures = ["held","ok","missing","not-found","uncertain","future"].map((id, i) => ({
      id, date: "2025-09-0" + (i + 1), status: id === "future" ? "not_started" : "finished",
      home_team: { id: "h", name: "Home" }, away_team: { id: "a", name: "Away" },
      score_home: 1, score_away: id === "ok" && scenario === "score" ? null : 0
    }));
    let attempts = 0, first = true;
    globalThis.fetch = async (input) => {
      const url = new URL(input);
      if (url.pathname === "/api/fixtures/season") {
        appendFileSync("calls", url.searchParams.get("season") + "\\n");
        const matches = first ? fixtures : [];
        first = false;
        return Response.json({ data: { matches } });
      }
      if (url.pathname !== "/api/forecasts/live") throw Error("Unexpected call");
      const id = url.searchParams.get("match");
      appendFileSync("calls", id + "\\n");
      if (id === "not-found") return Response.json({error: {code: "RESOURCE_NOT_FOUND", retry: false}}, {status: 404});
      if (id === "uncertain") {
        if (scenario === "offline" || (scenario === "retry" && attempts++ === 0)) return new Response("", {status: 503});
        if (scenario === "bad") return Response.json({model: {version: "v1"}});
        if (scenario === "proxy") return new Response("wrong route", {status: 404});
        if (scenario === "wrong") return Response.json({match: "old", points: [], model: {version: "v1"}});
      }
      return Response.json({match: id, model: {version: scenario === "mixed" ? "v2" : "v1"},
        points: id === "missing" ? [] : [{minute: 0, home: 0.5, draw: 0.25, away: scenario === "invalid" ? 0.9 : 0.25}]});
    };
  `;
  writeFileSync(file("offline.mjs"), stub);
  const result = spawnSync(process.execPath, ["--import", "./offline.mjs", "scripts/build-forecast-record.mjs", "held.json"],
    { cwd: local.path, encoding: "utf8", timeout: 15000 });
  assert.ifError(result.error);
  return { status: result.status, log: result.stdout + result.stderr, calls: readFileSync(file("calls"), "utf8").trim().split("\n"),
    record: JSON.parse(readFileSync(out("record"))), track: JSON.parse(readFileSync(out("track"))) };
}

test("a failed lookup counts separately from absence and leaves both previous outputs intact", (t) => {
  const result = build(t, "offline");
  assert.notEqual(result.status, 0);
  assert.match(result.log, /2 missing.*1 failed/);
  assert.match(result.log, /uncertain/);
  assert.deepEqual(result.record, { lastComplete: "record" });
  assert.deepEqual(result.track, { lastComplete: "track" });
  assert.equal(result.calls.filter((id) => id === "uncertain").length, 3);
});

test("recovered lookup, held prediction and real absences account for the complete sample", (t) => {
  const result = build(t, "retry");
  assert.equal(result.status, 0, result.log);
  assert.deepEqual(result.record.leagues, ["l_4WFCIZ", "l_0ErfuF", "l_1Isor4", "l_0ALvwF", "l_3FJFUl"]);
  assert.deepEqual(readRecord(result.record).map((m) => m.id), ["held", "ok", "uncertain"]);
  assert.deepEqual(result.record.coverage, { eligible: 5, missing: ["missing", "not-found"], failed: [], reused: ["held"] });
  assert.deepEqual(readRecord(result.record)[0].chances, [0.2, 0.3, 0.5]);
  assert.deepEqual(result.track, trackTable(readRecord(result.record)));
  assert.equal(result.calls.filter((id) => id === "uncertain").length, 2);
  assert.equal(result.calls.filter((id) => id === "2031/2032").length, 5);
  assert.ok(!result.calls.includes("held") && !result.calls.includes("future"));
});

for (const scenario of ["bad", "proxy", "wrong", "mixed", "score", "invalid"]) {
  test("invalid forecast sample retains the last complete pair — " + scenario, (t) => {
    const result = build(t, scenario);
    assert.notEqual(result.status, 0, result.log);
    assert.deepEqual(result.record, { lastComplete: "record" });
    assert.deepEqual(result.track, { lastComplete: "track" });
  });
}
