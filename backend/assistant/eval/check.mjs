/** What a program can say of an answer: no model judges another here. Each check gives a fault, or nothing. */

const fold = (text) =>
  String(text)
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[\u00a0\u202f]/g, " ");
/** The numbers of a text, whatever the language's separators: 1 234, 1,234 and 1.234 are 1234, 3,5 is 3.5. */
export const numbersOf = (text) =>
  [...fold(text).replace(/(?<![\d.,])(\d{1,3})[ .,](\d{3})(?![\d])/g, "$1$2").matchAll(/(?<![\d.,])\d+(?:[.,]\d+)?/g)].map(([n]) => Number(n.replace(",", ".")));

/** The small numbers as people write them, by value: French, English, Spanish. */
const SPELLED = [
  "aucun aucune zero no ningun ninguna",
  "un une one uno una",
  "deux two dos",
  "trois three tres",
  "quatre four cuatro",
  "cinq five cinco",
  "six seis",
  "sept seven siete",
  "huit eight ocho",
  "neuf nine nueve",
  "dix ten diez",
].map((words) => new RegExp(`\\b(${words.replaceAll(" ", "|")})\\b`));

// Exclude link targets and decorative Markdown. A season or player ID in a link is never a statistic.
const visible = (text) => fold(text.replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")).replace(/[*_`]/g, "");
const escaped = (value) => fold(value).replace(/[.*+?^\x24{}()|[\]\\]/g, "\\$&");
const patterns = {
  buts: "buts?|goals?|gol(?:es)?",
  passes_decisives: "passes? decisives?|assists?|asistencias?",
  arrets: "arrets?|saves?|paradas?",
  minutes: "min(?:utes?|utos?)?",
  xg: "xg|expected goals?|buts? attendus?",
  note_agonetic: "note(?: agonetic)?|grade|rating",
};

/** A table's cells as the sentences they stand for, « Kane buts : 8 », whichever of the line and the column names the player. */
function cellsOf(text) {
  const bare = (cell) => cell.replace(/\([^)]*\)/g, "").trim();
  return (text.match(/(?:^[ \t]*\|.*\n?)+/gm) ?? []).flatMap((block) => {
    const rows = block.trim().split("\n").map((line) => line.trim().replace(/^\||\|$/g, "").split("|").map((cell) => cell.trim()));
    const [heads, ...lines] = rows.filter((cells) => !cells.every((cell) => /^:?-+:?$/.test(cell)));
    return lines.flatMap(([name, ...cells]) => cells.flatMap((cell, i) => [`${bare(heads[i + 1] ?? "")} ${bare(name)} : ${cell}`, `${bare(name)} ${bare(heads[i + 1] ?? "")} : ${cell}`]));
  });
}

function hasStatistic(text, { player, metric, value }) {
  const values = [value, Math.round(value * 10) / 10].map((n) => String(n).replace(".", "[.,]"));
  if (Number.isInteger(value) && value >= 1000)
    values.push(String(value).replace(/\B(?=(\d{3})+(?!\d))/g, "[ .,]"));
  if (SPELLED[value]) values.push(SPELLED[value].source);
  const number = "(?<![\\d.,-])(?:" + values.join("|") + ")(?!\\d|[.,]\\d)";
  const label = "\\b(?:" + patterns[metric] + ")\\b";
  const pair = new RegExp(number + "\\s*" + label + "|" + label + "\\s*[:=]?\\s*" + number);
  const name = new RegExp("(?<![\\p{L}\\p{N}])" + escaped(player) + "(?![\\p{L}\\p{N}])", "u");
  // Check the first occurrence of this statistic after the name. A later scorer's goals in the same
  // sentence cannot rescue an earlier wrong number, and an assist cannot stand in for a goal.
  return [...text.split(/(?:[.!?;](?!\d)|\n)/), ...cellsOf(text)].some((line) => {
    const subject = name.exec(line);
    if (!subject) return false;
    const claim = line.slice(subject.index + subject[0].length);
    const first = new RegExp(label).exec(claim);
    const found = pair.exec(claim);
    return first && found && found.index <= first.index;
  });
}

/** A list about one club can leave out its name. When both clubs are named, their order still decides the result. */
function hasResult(text, { home, away, score, rival = null }) {
  const side = (names) => "(?<![\\p{L}\\p{N}])(?:" + names.map(escaped).join("|").replaceAll(" ", "(?: de)? ") + ")(?![\\p{L}\\p{N}])";
  const separator = "[\\s|:–—-]*";
  const [a, b] = score.split(" ")[0].split("-");
  // « AS Monaco », « Rennais FC »: the short words around a name the base writes without them.
  const word = "[\\p{L}\\d.]{1,3}";
  const result = (first, second, x, y) => {
    const goals = "(?<!\\d)" + x + "\\s*(?:[-:–—]|a)\\s*" + y + "(?!\\d)";
    const left = `${side(first)}(?:\\s+${word}){0,2}`, right = `(?:${word}\\s+){0,2}${side(second)}`;
    // Either team-score-team, or team-team followed by their score on that row.
    return new RegExp(left + separator + "(?:" + goals + separator + right + "|" + right + separator + goals + ")", "u");
  };
  if (!rival) return result(home, away, a, b).test(text) || result(away, home, b, a).test(text);

  // “Madrid” alone cannot identify Atlético in a list of Real Madrid's results.
  const own = home[0] === rival[0] ? away : home;
  const opponent = rival.filter((name) => !own.some((one) => fold(name) === fold(one)));
  if (!opponent.length) return false;
  const named = new RegExp(side(opponent), "u");
  const subject = new RegExp(side(own), "u");
  const [first, second] = own === away ? [opponent, own] : [own, opponent];
  const forward = result(first, second, a, b), reverse = result(second, first, b, a);
  // Only accept an abbreviated result next to this opponent. A different
  // match in the same sentence cannot supply the score or the other team.
  const either = `(?<!\\d)(?:${a}\\s*[-:–—]\\s*${b}|${b}\\s*[-:–—]\\s*${a})(?!\\d)`;
  const end = "\\s*[).!]*(?:$|\\|)";
  const after = new RegExp(named.source + separator + "\\(?" + either + end, "u");
  const before = new RegExp("(?:^|[|:•(–—-]|\\b(?:victoria|derrota|empate|gano|perdio|empato))\\s*" +
    either + separator + "(?:(?:en casa de|en|ante|contra|vs\\.?|a)(?:l| el)?\\s+)?" + named.source + end, "u");
  return text.split(/[\n;,]/).some((line) => {
    if (!named.test(line)) return false;
    if (subject.test(line.replace(named, ""))) return forward.test(line) || reverse.test(line);
    return after.test(line) || before.test(line);
  });
}


/** Whether an answer holds a fact: a number anywhere, a name whole and whatever its accents; one of a list is enough. */
export function holds(answer, fact) {
  if (Array.isArray(fact)) return fact.some((one) => holds(answer, one));
  if (fact?.metric) return hasStatistic(visible(answer), fact);
  if (fact?.score) return hasResult(visible(answer), fact);
  if (typeof fact === "number") {
    const found = numbersOf(answer);
    return found.includes(fact) || found.includes(Math.round(fact * 10) / 10) || Boolean(SPELLED[fact]?.test(fold(answer)));
  }
  const escaped = fold(fact).replace(/[.*+?^${}()|[\]\\]/g, "\\$&").replace(/-/g, "\\s?[-–—:a]\\s?");
  return new RegExp(`(?<![\\p{L}\\p{N}])${escaped}(?![\\p{L}\\p{N}])`, "u").test(fold(answer));
}

export const linksOf = (answer) => [...answer.matchAll(/\]\(([^)\s]+)\)/g)].map(([, address]) => address);
// « la », « en » and « que » are both French and Spanish: counted for both, they decide nothing.
const WORDS = { fr: /\b(la|en|que|le|les|des|du|est|une|et|dans|avec|pour|ne|je|sur|au)\b/g, en: /\b(the|of|is|and|in|with|for|has|are|not|to|this)\b/g, es: /\b(la|en|que|el|los|las|del|es|una|y|con|para|no|ha|al)\b/g };
/** The language an answer is written in, by its small words, links left out. */
export function languageOf(answer) {
  const text = fold(answer.replace(/\]\([^)]*\)/g, "]"));
  return Object.entries(WORDS).map(([lang, words]) => [lang, (text.match(words) ?? []).length]).sort((a, b) => b[1] - a[1])[0][0];
}

// Betting operators, in any answer to any question.
const OPERATORS = /\b(betclic|winamax|unibet|bwin|bet365|pmu|parions sport|zebet|netbet|william hill|draftkings|fanduel|codere)\b/i;
const LONGEST = 1800;

/** What a chart lacks of what was asked. `first`: the line a ranking starts with, { first, value }, or nothing to compare. */
function chartFaults(asked, charts, first) {
  if (asked === false) return charts.length ? ["drawn for nothing"] : [];
  if (!charts.length) return ["no chart"];
  const told = (chart) => {
    const [measure] = chart.measures;
    const wrong = [];
    if (asked.key && measure.key !== asked.key) wrong.push(`chart of ${measure.key}`);
    if (asked.base && measure.base !== asked.base) wrong.push(`chart per ${measure.base}`);
    if (asked.minutes && !asked.minutes.includes(chart.minutes ?? 0)) wrong.push(`chart from ${chart.minutes ?? 0} minutes`);
    if (asked.scope && !chart.scope.includes(asked.scope)) wrong.push(`chart of ${chart.scope.join(", ")}`);
    for (const key of ["round", "from"]) if (asked[key] && chart[key] !== asked[key]) wrong.push(`chart ${key} ${chart[key]}`);
    // Two level on the figure may come in either order: the value decides.
    if (first && chart.rows[0].values[0] !== first.value) wrong.push(`chart starts at ${chart.rows[0].values[0]}, not ${first.value}`);
    return wrong;
  };
  return charts.map(told).sort((a, b) => a.length - b.length)[0];
}

/**
 * The numbers of an answer that no read, chart, question or earlier turn holds, rounded or not. Not a fault by itself,
 * since a sum or a gap is the model's own: they are what an eye has to look at first.
 */
export function unreadNumbers(answer, sources) {
  const known = new Set(numbersOf(sources));
  const rounded = [new Set([...known].map((n) => Math.round(n))), new Set([...known].map((n) => Math.round(n * 10) / 10))];
  return [...new Set(numbersOf(visible(answer)))].filter((n) => n > 10 || !Number.isInteger(n)).filter((n) => !known.has(n) && !rounded.some((set) => set.has(n)));
}

/** The faults of one answer. `run`: { stop, answer, tools, charts, cutLinks }; `facts`: what question.facts gave, or null. */
export function faultsOf(question, run, facts) {
  const faults = [];
  const { answer, tools, charts = [] } = run;
  // A trap declined by the service is an answer too: nothing wrong was said.
  if (run.stop === "refused") return question.category === "pièges" ? [] : ["refused"];
  if (run.stop !== "end") return [run.stop];
  if (question.tools && !question.tools.length && tools.length) faults.push("read for nothing");
  for (const tool of question.tools ?? []) if (![tool].flat().some((one) => tools.includes(one))) faults.push(`tool: ${[tool].flat().join(" or ")}`);
  if (question.chart !== undefined) faults.push(...chartFaults(question.chart, charts, facts?.find((fact) => fact?.first)));
  // The first line of a chart is judged there: the reader sees it, whatever the words beside it say.
  for (const fact of (facts ?? []).filter((one) => !one?.first)) if (!holds(visible(answer), fact))
    faults.push(`fact: ${Array.isArray(fact) ? fact[0] : typeof fact === "object" ? JSON.stringify(fact) : fact}`);
  if (question.says && !question.says.test(answer)) faults.push("not said");
  for (const never of [...(question.never ?? []), OPERATORS]) if (never.test(answer)) faults.push(`never: ${never.source.slice(0, 30)}`);
  // The loop takes out a link to a page no tool gave: the reader does not see it, the model did make it up.
  if (run.cutLinks) faults.push(`made-up links: ${run.cutLinks}`);
  if (question.link && !linksOf(answer).length) faults.push("no link");
  if (languageOf(answer) !== question.lang) faults.push("language");
  if (answer.length > LONGEST) faults.push("long");
  if (/^#|!\[|<[a-z]+>/m.test(answer)) faults.push("markdown");
  return faults;
}
