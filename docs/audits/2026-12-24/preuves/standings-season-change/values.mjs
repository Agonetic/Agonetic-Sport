// Replay saved standings and fixtures. Only tables without stages can be checked against the season totals.
import fs from "node:fs";
const [, , dir] = process.argv;
const live = JSON.parse(fs.readFileSync(dir + "/live.json"));
const KO = /final|play|round of|quarter|semi|promotion|relegation|knock|qualif|^\s*1\s*\/\s*(?:2|4|8|16|32|64|128)\s*$/i;

function checkClubs(tables, totals) {
  if (![...totals.values()].some(([played]) => played)) return "no results";
  // A league can publish an overall table alongside complementary groups.
  const overall = tables.filter((t) => t.rows.length === totals.size);
  const blocks = overall.length === 1 && tables.length >= 3
    ? [overall, tables.filter((t) => t !== overall[0])]
    : [tables];
  const pointsByClub = new Map();
  for (const block of blocks) {
    const listed = new Set();
    for (const table of block) {
      for (const { id, points } of table.rows) {
        if (listed.has(id)) return `duplicate club ${id}`;
        if (pointsByClub.has(id) && pointsByClub.get(id) !== points) return `conflicting points for ${id}`;
        pointsByClub.set(id, points);
        listed.add(id);
      }
    }
    for (const id of totals.keys()) if (!listed.has(id)) return `missing club ${id}`;
  }
}

let clean = 0;
for (const r of Object.values(live)) {
  const body = r.current.body?.tables ? r.current.body : null; if (!body) continue;
  const fx = r.fixtures[body.season]?.body?.data?.matches; if (!fx) { console.log(r.id, r.name, "no fixtures for", body.season); continue; }
  const stat = new Map(), full = new Map();
  const results = new Set();
  const issues = [];
  let incomplete = false;
  for (const m of fx) {
    const settled = m.status === "finished" || m.status === "awarded";
    const playoff = m.has_playoff || KO.test(m.round_name || "");
    if (!settled && (playoff || !["not_started", "postponed", "in_play", "suspended"].includes(m.status))) continue;
    if (settled && m.id != null) {
      if (results.has(m.id)) issues.push(`unverified (duplicate result ${m.id})`);
      results.add(m.id);
    }
    if (!m.home_team?.id || !m.away_team?.id || (settled && ![m.score_home, m.score_away].every((n) => Number.isInteger(n) && n >= 0))) {
      incomplete = true;
      continue;
    }
    if (m.home_team.id === m.away_team.id) {
      issues.push(`unverified (same club on both sides: ${m.home_team.id})`);
      continue;
    }
    const totals = playoff ? [full] : [full, stat];
    for (const [t, g, a] of [[m.home_team, m.score_home, m.score_away], [m.away_team, m.score_away, m.score_home]]) {
      for (const map of totals) {
        const x = map.get(t.id) || [0, 0, 0, 0, 0, 0];
        // A scheduled league game establishes membership, never a result.
        if (settled) {
          x[0]++;
          x[g > a ? 1 : g === a ? 2 : 3]++;
          x[4] += g;
          x[5] += a;
        }
        map.set(t.id, x);
      }
    }
  }
  if (incomplete) issues.push("unverified fixture totals (missing team or score)");
  if (!body.tables.length) issues.push("unverified (no tables)");
  let regularOnly = false, fullOnly = false;
  for (const t of body.tables) {
    if (t.stage != null) issues.push(`unverified fixture totals for stage ${t.stage}`);
    if (t.incomplete) issues.push("unverified (incomplete table)");
    if (!t.rows?.length) { issues.push("unverified (empty table)"); continue; }
    for (const x of t.rows) {
      const deducted = x.deducted ?? 0;
      if (!Number.isInteger(deducted) || deducted < 0) issues.push(`unverified (invalid deduction for ${x.id})`);
      const pts = x.wins * 3 + x.draws - deducted;
      if (t.stage == null && !incomplete) {
        const v = [x.played, x.wins, x.draws, x.losses, x.goalsFor, x.goalsAgainst];
        const a = stat.get(x.id), b = full.get(x.id);
        const equal = (o) => o?.every((n, i) => n === v[i]);
        const regular = equal(a), all = equal(b);
        if (!regular && !all) issues.push(`${x.name}: table ${v.join("/")} vs matches ${(a || b || []).join("/")}`);
        else if (!all) regularOnly = true;
        else if (!regular) fullOnly = true;
      }
      if (x.points !== pts) issues.push(`${x.name}: ${x.points} pts for ${pts} computed`);
    }
    const pos = t.rows.map((x) => x.position); if (new Set(pos).size !== pos.length) issues.push(`shared rank in ${t.name}`);
    for (let i = 1; i < t.rows.length; i++) if (t.rows[i].points > t.rows[i - 1].points) issues.push(`order: ${t.name}${t.stage || ""} ${t.rows[i].name} ${t.rows[i].points} under ${t.rows[i - 1].points}`);
  }
  if (regularOnly && fullOnly) issues.push("unverified (rows disagree on including playoffs)");
  // An opponent from a playoff can be absent from the regular standings.
  if (!issues.length) {
    const problem = checkClubs(body.tables, fullOnly ? full : stat);
    if (problem) issues.push(`unverified (${problem})`);
  }
  const counted = body.source === "SportScore" || process.argv.includes("all");
  if (issues.length) console.log(r.id, r.name, body.source, body.season, issues.length, "|", issues.slice(0, counted ? 5 : 2).join(" ; "));
  else if (counted) clean++;
}
console.log(clean, process.argv.includes("all") ? "competitions" : "SportScore competitions", "with table rows matching finished and awarded results and ordered points");
