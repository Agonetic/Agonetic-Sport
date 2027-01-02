/**
 * Writes ../chart-view.mjs, the page of a chart as one text without anything to load: chart.css, chart.js, what the site's
 * chart computes (services/assistant-chart.js) and the site's own words in its 8 languages. Run it after a change to any
 * of them: tests/chart-view.test.mjs refuses an old one.
 *
 *   node backend/assistant/src/mcp/view/build.mjs
 */
import { readFileSync, writeFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { SUPPORTED_LANGUAGES } from "../../../../../dashboard/frontend/src/i18n/config.js";
import { assistantCopy } from "../../../../../dashboard/frontend/src/i18n/assistant-server.js";

const SITE = new URL("../../../../../dashboard/frontend/", import.meta.url);
const here = (name) => readFileSync(new URL(name, import.meta.url), "utf8");
/** The statistics a player can be ranked on (../../tools/players.mjs, METRICS, and recruiter.mjs, CRITERIA); held to them by M30. */
const METRICS = ["goals", "assists", "xg", "npxg", "xa", "shots", "shotsOnTarget", "chancesCreated", "bigChancesCreated", "touchesBox", "dribbles", "passesAccurate", "passAccuracy", "passesFinalThird", "duelsWon", "tackles", "interceptions", "recoveries", "clearances", "saves", "goalsPrevented", "fouls", "wasFouled", "duelRate", "blocks"];
/** The nine positions of the Score Agonetic (backend/api/src/routes/rankings.mjs, ROLE_LABEL). */
const ROLES = ["goalkeeper", "centre_back", "full_back", "defensive_midfielder", "central_midfielder", "wide_midfielder", "attacking_midfielder", "winger", "centre_forward"];

function textsOf(lang) {
  const site = JSON.parse(readFileSync(new URL(`public/i18n/core/${lang}.json`, SITE), "utf8"));
  const { minutes, played, more, since, until, shift, rounds, measures, comparison } = assistantCopy(lang).chart;
  const { reference, better, clubs } = comparison;
  return {
    minutes, played, more, since, until, shift, rounds,
    comparison: { reference, better, clubs: { better: clubs.better, average: clubs.average } },
    europe: site["home.top7Europe"],
    roles: Object.fromEntries(ROLES.map((role) => [role, site[`ranking.role.${role}`]])),
    match: Object.fromEntries(["one", "few", "many", "other"].flatMap((form) => (site[`common.match_${form}`] ? [[form, site[`common.match_${form}`]]] : []))),
    bases: { total: site["players.basisTotal"], perMatch: site["players.basisPerMatch"], per90: site["directory.per90"] },
    measures: { ...Object.fromEntries(METRICS.map((key) => [key, site[`metrics.${key}`]])), ...measures },
  };
}

/** Whole lines of comments and the blank ones: nobody reads them there. */
const bare = (code) => code.replace(/^\s*\/\*[\s\S]*?\*\/\s*$/gm, "").replace(/^\s*\/\/.*$/gm, "").replace(/\n\s*\n/g, "\n").trim();

export function chartView() {
  const texts = JSON.stringify(Object.fromEntries(SUPPORTED_LANGUAGES.map((lang) => [lang, textsOf(lang)])));
  const computed = readFileSync(new URL("src/services/assistant-chart.js", SITE), "utf8").replace(/^export /gm, "");
  const script = [`const TEXTS = ${texts};`, bare(computed), bare(here("chart.js"))].join("\n");
  return `<!doctype html>\n<html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Agonetic Sport</title><style>\n${bare(here("chart.css"))}\n</style></head><body><script type="module">\n${script}\n</script></body></html>\n`;
}
export const chartModule = () => `// Written by view/build.mjs: change its sources, not this file.\nexport const CHART_VIEW = ${JSON.stringify(chartView())};\n`;

if (import.meta.url === pathToFileURL(process.argv[1] ?? "").href) writeFileSync(new URL("../chart-view.mjs", import.meta.url), chartModule());
