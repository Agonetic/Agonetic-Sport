// The forecasts at kick-off of every match played in five leagues since August 2025, beside the results, for
// « Précision » (docs/FAILURE_MODES_TOOLS.md § 3). A match can use a held forecast or minute zero of
// /api/forecasts/live, which may itself use saved inputs. builtAt dates the compilation.
//   node dashboard/scripts/build-forecast-record.mjs [held.json]
import { existsSync, mkdtempDisposableSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";
import { FIVE_IDS } from "../shared/competition-scope.js";
import { readRecord, trackTable } from "../frontend/src/services/forecast-record.js";

const API = "https://dngp6kh9jx2bl.cloudfront.net";
const LEAGUES = [...FIVE_IDS];
const OUT = fileURLToPath(new URL("../frontend/public/data/", import.meta.url));
const held = process.argv[2] ? JSON.parse(readFileSync(process.argv[2], "utf8")) : {};
const now = new Date();
const current = now.getUTCFullYear() - Number(now.getUTCMonth() < 6);
const matches = new Map();

async function get(path, parse, allowMissing = false) {
  for (let attempt = 0; ; attempt++) {
    try {
      const response = await fetch(API + path, { signal: AbortSignal.timeout(15000) });
      const body = await response.json();
      if (allowMissing && response.status === 404 && body?.error?.code === "RESOURCE_NOT_FOUND" && body.error.retry === false) return null;
      if (!response.ok) throw Error(`${path}: ${response.status}`);
      return parse(body);
    } catch (error) {
      if (attempt === 2) throw error;
      await delay(250 * 2 ** attempt);
    }
  }
}

for (let year = 2025; year <= current; year++) {
  for (const [k, league] of LEAGUES.entries()) {
    const params = new URLSearchParams({ league, season: `${year}/${year + 1}`, detail: "nav" });
    const fixtures = await get("/api/fixtures/season?" + params, (body) => {
      if (!Array.isArray(body?.data?.matches)) throw Error(`Invalid calendar for ${params}`);
      return body.data.matches;
    });
    for (const m of fixtures) {
      if (m.status !== "finished") continue;
      if (!m.id || !m.date || !m.home_team?.id || !m.away_team?.id || matches.has(m.id) ||
          ![m.score_home, m.score_away].every((n) => Number.isInteger(n) && n >= 0)) throw Error(`Incomplete or duplicate result for ${m.id}`);
      matches.set(m.id, { ...m, k });
    }
  }
}

function prediction(p, v) {
  if (!v || !Array.isArray(p) || p.length !== 3 || !p.every((n) => Number.isFinite(n) && n >= 0 && n <= 1) ||
      Math.abs(p[0] + p[1] + p[2] - 1) > 0.0002) throw Error("Invalid kick-off forecast");
  return { p, v };
}

function readMatch(id) {
  if (held[id]?.p) {
    const saved = prediction(held[id].p, held[id].v);
    coverage.reused.push(id);
    return saved;
  }
  return get("/api/forecasts/live?" + new URLSearchParams({ match: id }), (live) => {
    if (live?.match !== id || !Array.isArray(live.points) || !live.model?.version) throw Error("Incomplete match response");
    const start = live.points.find((point) => point.minute === 0);
    return start ? prediction([start.home, start.draw, start.away], live.model.version) : null;
  }, true);
}

const coverage = { eligible: matches.size, missing: [], failed: [], reused: [] };
const queue = matches.values();
await Promise.all(Array.from({ length: 8 }, async () => {
  for (const match of queue) {
    try {
      match.prediction = await readMatch(match.id);
      if (!match.prediction) coverage.missing.push(match.id);
    } catch {
      coverage.failed.push(match.id);
    }
  }
}));
coverage.missing.sort();
coverage.failed.sort();
coverage.reused.sort();

const clubs = new Map(), at = (team) => {
  if (!clubs.has(team.id)) clubs.set(team.id, [clubs.size, team.name]);
  return clubs.get(team.id)[0];
};
const rows = [];
let model = null;
for (const m of matches.values()) {
  if (!m.prediction) continue;
  const { p, v } = m.prediction;
  if (model && model !== v) throw Error("Mixed forecast versions");
  model = v;
  const h = Math.round(1000 * p[0]), d = Math.min(1000 - h, Math.round(1000 * p[1]));
  rows.push([m.id, m.date, m.k, at(m.home_team), at(m.away_team), m.score_home, m.score_away, h, d, 1000 - h - d]);
}
console.log(`${rows.length} of ${coverage.eligible} matches, ${coverage.missing.length} missing, ${coverage.failed.length} failed`);
if (coverage.failed.length || !rows.length) throw Error(`Incomplete forecast sample. Failed matches: ${coverage.failed.join(", ")}`);
rows.sort((a, b) => a[1].localeCompare(b[1]) || a[0].localeCompare(b[0]));
const record = {
  builtAt: now.toISOString().slice(0, 10), model, leagues: LEAGUES, coverage,
  clubs: [...clubs].map(([id, [, name]]) => [id, name]), matches: rows,
};
const track = trackTable(readRecord(record));

// Prepare both outputs before replacing either. Keep the previous track for a failed second rename.
const staging = mkdtempDisposableSync(join(OUT, ".forecasts-"));
const recordPath = join(OUT, "forecast-record.json"), trackPath = join(OUT, "forecast-track.json");
const nextTrack = join(staging.path, "track"), nextRecord = join(staging.path, "record");
try {
  writeFileSync(nextRecord, JSON.stringify(record));
  writeFileSync(nextTrack, JSON.stringify(track));
  const previous = existsSync(trackPath) ? readFileSync(trackPath) : null;
  renameSync(nextTrack, trackPath);
  try {
    renameSync(nextRecord, recordPath);
  } catch (error) {
    if (previous) writeFileSync(nextTrack, previous);
    if (previous) renameSync(nextTrack, trackPath);
    else renameSync(trackPath, nextTrack);
    throw error;
  }
} finally {
  staging.remove();
}
