import { stageKind } from "../../../shared/tournament-stages.js";
import { normalizeText } from "../model.js";

const STAGES = [
  { key: "round64", label: "Trente-deuxièmes de finale" },
  { key: "round32", label: "Seizièmes de finale" },
  { key: "round16", label: "Huitièmes de finale" },
  { key: "quarter", label: "Quarts de finale" },
  { key: "semi", label: "Demi-finales" },
  { key: "final", label: "Finale" },
];

const STAGE_ORDER = STAGES.map((stage) => stage.key);
const STAGE_ROUND_NAME = {
  round64: "1/32",
  round32: "1/16",
  round16: "1/8",
  quarter: "1/4",
  semi: "1/2",
  final: "Final",
  third: "Third place",
};

function matchExactKnockoutStage(name) {
  if (/^(?:1\/32|round of 64|trente deuxiemes de finale)$/.test(name))
    return "round64";
  if (/^(?:1\/16|round of 32|seiziemes de finale)$/.test(name))
    return "round32";
  if (/^(?:1\/8|round of 16|huitiemes de finale)$/.test(name)) return "round16";
  if (/^(?:1\/4|quarter ?finals?|quarts? de finale)$/.test(name))
    return "quarter";
  if (/^(?:1\/2|semi ?finals?|demi finales?)$/.test(name)) return "semi";
  // The archives' names of the third-place match: « Third place match », « Third-place play-off », « Match for third place ».
  if (
    /^(?:third place(?: match| play ?off)?|match for third place|match pour la troisieme place|bronze)$/.test(
      name,
    )
  )
    return "third";
  if (/^(?:final|finale|grand final)$/.test(name)) return "final";
  return null;
}

const KNOWN_BRACKET_PREFIX =
  /^(?:apertura|clausura|(?:(?:eastern|western)\s+)?conference|promotion(?: play ?offs?)?|relegation(?: play ?outs?| play ?offs?)?|play ?offs?|play ?outs?|championship|finals?)$/i;

const BRACKET_PREFIXES = [
  /^(.+?)(?:\s+[-–—]\s+|\s*:\s*)(.+)$/, // "Promotion Play-offs - Semi-final", "Play-offs: Final"
  /^(.+?)\s+(1\/32|1\/16|1\/8|1\/4|1\/2|round of (?:64|32|16)|quarter[- ]?finals?|semi[- ]?finals?|grand[- ]?final|final|finale)$/i, // "Apertura Final"
  /^([a-zA-Z ]+?)[-–—](.+)$/, // Compact dash after a name, never "1/4-final".
];

const roundWords = (value) =>
  normalizeText(value).replace(/[-–—]/g, " ").replace(/\s+/g, " ").trim();

function parsePrefixedKnockout(value) {
  const raw = String(value ?? "").trim();
  if (!raw) return null;
  // Ordinary hyphenated round names like "Semi-final" are unprefixed stages.
  const exact = matchExactKnockoutStage(roundWords(raw));
  if (exact) return { stage: exact, prefix: "" };
  for (const pattern of BRACKET_PREFIXES) {
    const parts = pattern.exec(raw);
    if (!parts || !KNOWN_BRACKET_PREFIX.test(roundWords(parts[1]))) continue;
    const stage = matchExactKnockoutStage(roundWords(parts[2]));
    if (stage) return { stage, prefix: parts[1].trim() };
  }
  return null;
}

/** Extract a sub-tournament prefix before a knockout stage (e.g. "Apertura - Quarter-finals" -> "Apertura"). */
export function knockoutBracketPrefix(value) {
  return parsePrefixedKnockout(value)?.prefix || "";
}

export function knockoutStage(value) {
  return parsePrefixedKnockout(value)?.stage || null;
}

const teamName = (value) => normalizeText(value).trim().replace(/\s+/g, " ");
const teamKey = (team) =>
  team?.id ? "id:" + team.id : "name:" + teamName(team?.name);
const scorePair = (a, b) =>
  Number.isInteger(a) && a >= 0 && Number.isInteger(b) && b >= 0
    ? [a, b]
    : null;
const dateOrder = (a, b) =>
  (a.date || "9999").localeCompare(b.date || "9999") ||
  (a.number || 0) - (b.number || 0) ||
  String(a.key).localeCompare(String(b.key));

const DAY = 86400000;
const noon = (day) => Date.parse(String(day).slice(0, 10) + "T12:00:00Z");
const fixtureStage = (round) =>
  knockoutStage(round) ?? (stageKind(round) === "group" ? "group" : null);

/**
 * Attach the unique collected match in the same edition and day window. Keep the
 * archive's round, period scores and side order, including when native sides are reversed.
 */
export function attachNativeMatches(
  matches,
  nativeMatches,
  sameTeam = (a, b) => teamName(a) === teamName(b),
  { exactDay = false } = {},
) {
  const collected = (nativeMatches || []).flatMap((match) => {
    const home = match.home_team || match.home,
      away = match.away_team || match.away;
    if (
      !match.id ||
      !match.date ||
      !home?.name ||
      !away?.name ||
      match.status === "canceled"
    )
      return [];
    return [
      {
        match,
        home,
        away,
        at: noon(match.date),
        stage: fixtureStage(match.round_name || match.roundName),
      },
    ];
  });
  const owners = new Map();
  const candidates = (matches || []).map((match) => {
    if (!match.date || match.status === "canceled") return null;
    const at = noon(match.date),
      stage = fixtureStage(match.roundName);
    const found = collected.filter(
      (row) =>
        Math.abs(row.at - at) <= (exactDay ? 0 : DAY) &&
        (!stage || !row.stage || stage === row.stage) &&
        ((sameTeam(row.home.name, match.home) &&
          sameTeam(row.away.name, match.away)) ||
          (sameTeam(row.home.name, match.away) &&
            sameTeam(row.away.name, match.home))),
    );
    if (found.length !== 1) return null;
    const [candidate] = found;
    const id = candidate.match.id;
    owners.set(id, (owners.get(id) || 0) + 1);
    return candidate;
  });
  return (matches || []).map((match, index) => {
    const candidate = candidates[index];
    if (!candidate || owners.get(candidate.match.id) !== 1) return match;
    const { match: native, home, away } = candidate;
    const [first, second] = sameTeam(home.name, match.home)
      ? [home, away]
      : [away, home];
    return {
      ...match,
      id: native.id,
      homeImage: first.image_url || first.imageUrl || match.homeImage,
      awayImage: second.image_url || second.imageUrl || match.awayImage,
    };
  });
}

const fixtureOrder = (a, b) =>
  dateOrder({ date: a.date, key: a.id }, { date: b.date, key: b.id });
const gameOrder = (a, b) => fixtureOrder(a.match, b.match);
const nativeRound = (match, rounds) =>
  rounds?.[match.id]?.name ?? String(match.round_name ?? "").trim();
function nativeGame(match) {
  const home = match.home_team || match.home,
    away = match.away_team || match.away;
  return { match, home, away, a: teamKey(home), b: teamKey(away) };
}
const images = ({ home, away }) => ({
  homeImage: home.image_url || home.imageUrl,
  awayImage: away.image_url || away.imageUrl,
});
const turn = (pair, swap) => (pair && swap ? [pair[1], pair[0]] : pair);
const shootout = ({ match, a }, firstHome) =>
  turn(
    scorePair(match.score_penalty_home, match.score_penalty_away),
    a !== firstHome,
  );

function nativeLeg(game, firstHome = game.a, showPenalties = true) {
  const { match, home, away, a } = game;
  const finished = match.status === "finished" || match.finished === true;
  return {
    id: match.id,
    date: match.date || "",
    home: home.name,
    away: away.name,
    score: finished
      ? turn(
          scorePair(
            match.score_home ?? home.score,
            match.score_away ?? away.score,
          ),
          a !== firstHome,
        )
      : null,
    ...(showPenalties && {
      penalties: finished ? shootout(game, firstHome) : null,
    }),
    status: finished ? "finished" : "scheduled",
  };
}

function aggregate(legs) {
  if (!legs.every((leg) => leg.status === "finished" && leg.score)) return null;
  return legs.reduce(
    (sum, leg) => [sum[0] + leg.score[0], sum[1] + leg.score[1]],
    [0, 0],
  );
}

const winningPair = ({ score, penalties }) =>
  penalties && penalties[0] !== penalties[1] ? penalties : score;

/** Combine both legs of a European tie, always scoring in the displayed team order. */
export function nativeKnockoutMatches(matches, rounds) {
  const ties = new Map();
  for (const match of matches || []) {
    const roundName = nativeRound(match, rounds);
    const stage = knockoutStage(roundName);
    const game = nativeGame(match);
    const { home, away, a, b } = game;
    if (!stage || !home?.name || !away?.name || a === b) continue;
    const key = stage + ":" + [a, b].sort().join("|");
    if (!ties.has(key)) ties.set(key, { key, stage, roundName, games: [] });
    ties.get(key).games.push(game);
  }
  return [...ties.values()].flatMap(({ key, stage, roundName, games }) => {
    if (games.length > 2) return [];
    games.sort(gameOrder);
    const first = games[0];
    const legs = games.map((game) => nativeLeg(game, first.a, false));
    const final = stage === "final";
    const score = legs.length === (final ? 1 : 2) ? aggregate(legs) : null;
    return [
      {
        key,
        id: final && legs.length === 1 ? legs[0].id : null,
        date: legs[0].date,
        home: first.home.name,
        away: first.away.name,
        ...images(first),
        roundName,
        score,
        penalties: score ? shootout(games.at(-1), first.a) : null,
        status: score ? "finished" : "scheduled",
        legs: final ? [] : legs,
      },
    ];
  });
}

function winner(match) {
  const pair = winningPair(match);
  if (!pair || pair[0] === pair[1]) return null;
  return teamName(pair[0] > pair[1] ? match.home : match.away);
}
function predecessor(name, previous, used) {
  const reference = /^(?:winner|vainqueur)\s+(?:of\s+)?match\s*(\d+)$/i.exec(
    String(name).trim(),
  );
  const target = teamName(name);
  const candidates = previous.filter((match) => {
    if (used.has(match.key)) return false;
    if (reference) return match.number === Number(reference[1]);
    if (!target) return false;
    // A tie without a score (a walkover, a round to come) is its two teams': the one candidate links, two link nothing.
    const won = match.status === "finished" ? winner(match) : null;
    return won
      ? won === target
      : [teamName(match.home), teamName(match.away)].includes(target);
  });
  return candidates.length === 1 ? candidates[0] : null;
}

// A first knockout round the archives name without its size (1934's « Preliminary round », 1938's « First round »).
const FIRST_ROUND = /^(?:first|preliminary|1st) round$/i;

const pairKey = (match) =>
  [teamName(match.home), teamName(match.away)].sort().join("|");

/**
 * A replayed tie as one tie (1934, 1938: « Quarter-finals, Replays »): the first match takes the replay's score, day and
 * notes, in its own team order, and is marked « match rejoué ». A replay whose first match the source does not hold is
 * left as it is, out of the bracket.
 */
export function mergeCupReplays(matches) {
  const rows = [...(matches || [])];
  const replays = new Map(),
    dropped = new Set();
  for (const match of rows) {
    const base = /^(.+?),?\s+replays?$/i.exec(
      String(match.roundName || "").trim(),
    )?.[1];
    if (!base || (!knockoutStage(base) && !FIRST_ROUND.test(base))) continue;
    const first = rows.find(
      (row) =>
        row !== match &&
        String(row.roundName || "")
          .trim()
          .toLowerCase() === base.toLowerCase() &&
        pairKey(row) === pairKey(match) &&
        !replays.has(row.key),
    );
    if (!first) continue;
    const swapped = teamName(first.home) !== teamName(match.home);
    replays.set(first.key, {
      ...first,
      key: match.key,
      id: match.id,
      number: match.number,
      date: match.date,
      score: turn(match.score, swapped),
      penalties: turn(match.penalties, swapped),
      status: match.status,
      notes: [...new Set([...(match.notes || []), "match rejoué"])],
      replayOf: { id: first.id, date: first.date, score: first.score },
    });
    dropped.add(match.key);
  }
  return replays.size
    ? rows.flatMap((match) =>
        dropped.has(match.key) ? [] : [replays.get(match.key) || match],
      )
    : rows;
}

/** Connect rounds only when the source makes every displayed crossing unambiguous. */
export function buildKnockoutBracket(matches) {
  const groups = new Map(),
    thirdPlace = [],
    unnamed = [];
  for (const match of mergeCupReplays(matches)) {
    const stage = knockoutStage(match.roundName) || knockoutStage(match.round);
    if (
      !stage &&
      !match.group &&
      FIRST_ROUND.test(String(match.roundName || "").trim())
    )
      unnamed.push(match);
    if (!stage) continue;
    if (stage === "third") {
      thirdPlace.push(match);
      continue;
    }
    const rows = groups.get(stage) || [];
    rows.push(match);
    groups.set(stage, rows);
  }
  // That first round is the round before the first named one when it holds exactly twice its ties.
  const firstNamed = STAGES.findIndex((stage) => groups.has(stage.key));
  if (
    firstNamed > 0 &&
    unnamed.length === groups.get(STAGES[firstNamed].key).length * 2
  )
    groups.set(STAGES[firstNamed - 1].key, unnamed);
  let rounds = STAGES.filter((stage) => groups.has(stage.key)).map((stage) => ({
    ...stage,
    matches: groups.get(stage.key).sort(dateOrder),
  }));
  let preliminary = null;
  const isUefaPlayoff =
    rounds.length > 1 &&
    rounds[0].key === "round32" &&
    rounds[1].key === "round16" &&
    rounds[0].matches.length === rounds[1].matches.length &&
    rounds[0].matches.some((match) => match.legs?.length);
  const isDomesticPlayIn = (() => {
    if (
      rounds.length <= 1 ||
      rounds[0].matches.length > rounds[1].matches.length
    ) {
      return false;
    }
    const r0Teams = new Set(
      rounds[0].matches
        .flatMap((m) => [teamName(m.home), teamName(m.away)])
        .filter(Boolean),
    );
    const r1RawNames = rounds[1].matches
      .flatMap((m) => [m.home, m.away])
      .filter(Boolean);
    let advancing = 0,
      realByes = 0;
    for (const raw of r1RawNames) {
      const tn = teamName(raw);
      if (!tn) continue;
      if (r0Teams.has(tn)) advancing++;
      else if (!isPlaceholderName(raw)) realByes++;
    }
    const hasPlaceholder = r1RawNames.some((raw) => isPlaceholderName(raw));
    // Domestic play-in / Wild Card rounds where top seeds receive a bye into rounds[1]
    // (e.g. A-League & Serie B 2 QF -> 2 SF, Austrian BL 1 SF -> 1 Final, MLS 2 Wild Card -> 8 R16).
    return (
      (advancing > 0 && realByes > 0) ||
      (hasPlaceholder &&
        realByes > 0 &&
        rounds[0].matches.length < rounds[1].matches.length)
    );
  })();
  if (isUefaPlayoff || isDomesticPlayIn) {
    preliminary = { ...rounds[0], label: "Barrages" };
    rounds = rounds.slice(1);
  }
  const ordered = rounds.map((round) => ({ ...round }));
  let connected = ordered.length > 1;
  for (let index = ordered.length - 1; connected && index > 0; index--) {
    const current = ordered[index].matches,
      previous = ordered[index - 1].matches;
    if (previous.length !== current.length * 2) {
      connected = false;
      break;
    }
    const used = new Set(),
      reordered = [];
    for (const match of current) {
      for (const name of [match.home, match.away]) {
        const found = predecessor(name, previous, used);
        if (!found) {
          connected = false;
          break;
        }
        used.add(found.key);
        reordered.push(found);
      }
      if (!connected) break;
    }
    if (connected) ordered[index - 1].matches = reordered;
  }
  return {
    rounds: connected ? ordered : rounds,
    connected,
    preliminary,
    thirdPlace: thirdPlace.sort(dateOrder),
  };
}

export { winner as bracketWinner };

/**
 * The bracket as two halves towards its final: per round, its first half on the left and its second on the right, in
 * bracket order; `half` slots a side; the final alone, the third-place match and the champion (the final's winner, by
 * the shoot-out when the score is level; nobody for a final unplayed or undecided). Null when the crossings are not
 * known or there is no final: the rounds are then listed one by one.
 */
export function bracketSides(bracket) {
  const rounds = bracket?.rounds || [],
    last = rounds.at(-1);
  if (
    !last ||
    last.key !== "final" ||
    last.matches.length !== 1 ||
    (rounds.length > 1 && !bracket.connected)
  )
    return null;
  const sides = rounds.slice(0, -1);
  if (
    sides.some(
      (round, index) => round.matches.length !== 2 ** (sides.length - index),
    )
  )
    return null;
  const final = last.matches[0],
    won = final.status === "finished" ? winner(final) : null;
  return {
    half: sides.length ? sides[0].matches.length / 2 : 1,
    rounds: sides.map((round) => ({
      key: round.key,
      label: round.label,
      left: round.matches.slice(0, round.matches.length / 2),
      right: round.matches.slice(round.matches.length / 2),
    })),
    final,
    third: bracket.thirdPlace?.[0] || null,
    champion: won
      ? teamName(final.home) === won
        ? final.home
        : final.away
      : null,
  };
}
export function bracketTeamLabel(name) {
  return String(name || "À déterminer")
    .replace(/^Winner Match (\d+)$/i, "Vainqueur match $1")
    .replace(/^Winner QF (\d+)$/i, "Vainqueur QF $1")
    .replace(/^Winner SF (\d+)$/i, "Vainqueur DF $1")
    .replace(/^Winner Group ([A-Z])$/i, "1er groupe $1")
    .replace(/^3rd Group /i, "3e groupe ");
}

/** Combine only explicitly identified, reversed home-and-away cup ties. */
export function combineCupLegs(matches) {
  const groups = new Map();
  for (const match of matches || []) {
    const stage = knockoutStage(match.roundName) || knockoutStage(match.round);
    if (!stage || stage === "final" || stage === "third") continue;
    const names = [teamName(match.home), teamName(match.away)];
    if (!names[0] || !names[1] || names[0] === names[1]) continue;
    const key = stage + ":" + names.sort().join("|");
    const rows = groups.get(key) || [];
    rows.push(match);
    groups.set(key, rows);
  }
  const replacements = new Map(),
    omitted = new Set();
  for (const rows of groups.values()) {
    if (rows.length !== 2) continue;
    const [first, second] = rows.sort(dateOrder);
    if (
      !first.date ||
      !second.date ||
      first.date === second.date ||
      teamName(first.home) !== teamName(second.away) ||
      teamName(first.away) !== teamName(second.home)
    )
      continue;
    const legs = [first, second].map((match, index) => ({
      ...(match.id && { id: match.id }),
      date: match.date,
      home: match.home,
      away: match.away,
      status: match.status,
      score: turn(match.score, index === 1) || null,
    }));
    const score = aggregate(legs);
    const penalties = turn(second.penalties, true) || null;
    replacements.set(first.key, {
      ...first,
      id: null,
      score,
      penalties,
      legs,
      status: score ? "finished" : "scheduled",
    });
    omitted.add(second.key);
  }
  return (matches || []).flatMap((match) =>
    omitted.has(match.key) ? [] : [replacements.get(match.key) || match],
  );
}

/** Preserve individual games when a newly discovered cup has no leg format. */
export function nativeSingleKnockoutMatches(matches, rounds) {
  return (matches || []).flatMap((match) => {
    const roundName = nativeRound(match, rounds);
    const game = nativeGame(match);
    if (!knockoutStage(roundName) || !game.home?.name || !game.away?.name)
      return [];
    return [
      {
        key: "native:" + match.id,
        ...nativeLeg(game),
        ...images(game),
        roundName,
      },
    ];
  });
}

// ---------------------------------------------------------------------------
// Domestic championship playoff brackets (GH #440 / VI-226)
// ---------------------------------------------------------------------------

const PLACEHOLDER_RE = /^(?:winner|loser|vainqueur|tbd|tbc|bye)\b/i;
const REGULAR_ROUND_RE =
  /^(?:\d+|(?:round|matchday|journ[eé]e|spieltag|giornata|jornada)\s*\d+)$/i;

const roundOf = (match, rounds) => String(nativeRound(match, rounds)).trim();

const isPlaceholderName = (name) => {
  const text = String(name ?? "").trim();
  if (!text) return false;
  if (PLACEHOLDER_RE.test(text)) return true;
  if (!text.includes("/")) return false;
  const parts = text
    .split("/")
    .map((p) => p.trim())
    .filter(Boolean);
  return parts.length >= 2 && parts.some((p) => PLACEHOLDER_RE.test(p));
};

const dayDiff = (a, b) => {
  const ta = noon(a),
    tb = noon(b);
  return Number.isFinite(ta) && Number.isFinite(tb)
    ? Math.abs(ta - tb) / DAY
    : Infinity;
};

/** Deduplicate identical (same date + same team pair) fixture rows, preferring named & scored rows. */
function dedupeDomesticMatches(matches, rounds) {
  const bySlot = new Map();
  const rankRow = (m) => {
    const rn = roundOf(m, rounds);
    const fin = m.status === "finished" || m.finished === true ? 1 : 0;
    const sc =
      Number.isInteger(m.score_home) && Number.isInteger(m.score_away) ? 1 : 0;
    return (knockoutStage(rn) ? 8 : rn ? 4 : 0) + fin * 2 + sc;
  };
  for (const match of matches || []) {
    if (!match || match.status === "canceled") continue;
    const home = match.home_team || match.home,
      away = match.away_team || match.away;
    if (!home?.name || !away?.name) continue;
    const a = teamKey(home),
      b = teamKey(away);
    if (a === b) continue;
    const day = String(match.date || "").slice(0, 10);
    const slot = day ? `${day}|${[a, b].sort().join("|")}` : `id:${match.id}`;
    const prev = bySlot.get(slot);
    if (!prev || rankRow(match) > rankRow(prev)) bySlot.set(slot, match);
  }
  return [...bySlot.values()];
}

/** Score in first-leg team order, even when the deciding game or shoot-out has the sides reversed. */
function buildDomesticTie(
  key,
  stage,
  games,
  { competitionId, isSeries = false } = {},
) {
  if (games.length > 3) return null;
  games.sort(gameOrder);
  const first = games[0];
  const legs = games.map((game) => nativeLeg(game, first.a));
  const leg = legs[0];
  const tie = {
    key,
    id: null,
    date: leg.date,
    home: leg.home,
    away: leg.away,
    ...images(first),
    roundName: STAGE_ROUND_NAME[stage],
    legs,
  };
  // MLS adopted best-of-three in the first round in 2023.
  const series =
    games.length === 3 ||
    isSeries ||
    (competitionId === "l_0eg6C9" &&
      stage === "round16" &&
      (!leg.date || leg.date >= "2023"));
  if (!series) {
    if (legs.length === 1) return { ...tie, ...leg, legs: [] };
    const score = aggregate(legs);
    return {
      ...tie,
      score,
      penalties: score ? legs.at(-1).penalties : null,
      status: score ? "finished" : "scheduled",
    };
  }
  const wins = [0, 0];
  for (const game of legs) {
    const pair = game.score && winningPair(game);
    if (pair && pair[0] !== pair[1]) wins[pair[0] > pair[1] ? 0 : 1]++;
  }
  const decided = wins.some((n) => n >= 2);
  return {
    ...tie,
    score: decided ? wins : null,
    penalties: null,
    status: decided ? "finished" : "scheduled",
    legs: decided ? legs.filter((g) => g.status === "finished") : legs,
    seriesFormat: "bo3",
  };
}

/**
 * Reconstruct a verified post-regular elimination tree when a league's playoffs carry no round_name
 * (e.g. USL Championship 8->4->2->1, Canadian Premier League 2x2->1, MLS 2026 Bo3 + QF + SF placeholders).
 * Rejects round-robin split pools (Veikkausliiga, Besta deild, LigaPro) via the strict elimination invariant:
 * at most ONE club from any tie in wave w-1 may advance into wave w.
 */
function reconstructUnlabelledPlayoffTies(cleanMatches, rounds, options = {}) {
  const dated = cleanMatches.filter((m) => m.date).sort(fixtureOrder);
  if (!dated.length) return [];

  let candidates = [];
  let partialPreviewFallback = false;
  const regularDated = dated.filter((m) =>
    REGULAR_ROUND_RE.test(roundOf(m, rounds)),
  );
  if (regularDated.length > 0) {
    const lastRegDate = regularDated.at(-1).date;
    candidates = dated.filter(
      (m) => !roundOf(m, rounds) && m.date > lastRegDate,
    );
  } else {
    // Mode B: all matches unlabelled (e.g. MLS 2026). Use uniform SportScore regular-season played count
    // (when full-season fixtures are loaded) or explicit knockout placeholders ('Winner QF 1', etc.).
    const st = options.standings;
    let regularCount = null;
    let teamCount = 0;
    if (
      st?.source === "SportScore" &&
      Array.isArray(st.tables) &&
      st.tables.length
    ) {
      const regTables = st.tables.filter(
        (t) => !t.stage || t.stage === "regular",
      );
      const allRows = (regTables.length ? regTables : st.tables).flatMap(
        (t) => t.rows || [],
      );
      const counts = new Set(
        allRows
          .map((r) => r.played)
          .filter((p) => Number.isInteger(p) && p > 0),
      );
      if (allRows.length >= 4 && counts.size === 1) {
        regularCount = [...counts][0];
        teamCount = allRows.length;
      }
    }
    if (regularCount != null) {
      const seen = new Map();
      const postReg = [];
      let reachedRegular = false;
      for (const m of dated) {
        const h = m.home_team || m.home,
          a = m.away_team || m.away;
        const hk = teamKey(h),
          ak = teamKey(a);
        const placeholder =
          isPlaceholderName(h.name) || isPlaceholderName(a.name);
        if (
          !placeholder &&
          (seen.get(hk) || 0) >= regularCount &&
          (seen.get(ak) || 0) >= regularCount
        ) {
          reachedRegular = true;
          postReg.push(m);
        } else if (placeholder) {
          postReg.push(m);
        } else if (m.status === "finished" || m.finished === true) {
          seen.set(hk, (seen.get(hk) || 0) + 1);
          seen.set(ak, (seen.get(ak) || 0) + 1);
        }
      }
      if (reachedRegular) candidates = postReg;
    }
    if (!candidates.length) {
      const placeholders = dated.filter((m) => {
        const h = m.home_team || m.home,
          a = m.away_team || m.away;
        return isPlaceholderName(h.name) || isPlaceholderName(a.name);
      });
      if (placeholders.length >= 2) {
        const cutoff = noon(placeholders[0].date) - 21 * DAY;
        candidates = dated.filter((m) => noon(m.date) >= cutoff);
      } else if (
        regularCount >= 24 &&
        dated.length < (teamCount * regularCount) / 2 &&
        dated.every((m) => m.status === "finished" || m.finished === true)
      ) {
        // Partial fixture preview of a completed unlabelled-playoff league (e.g. finished MLS Cup after Dec 18
        // when no placeholders remain): isolate trailing block after any >= 10-day post-regular break;
        // gated below on a strictly narrowing >= 3-round connected elimination bracket ending in 1 final.
        let splitIdx = 0;
        for (let i = 1; i < dated.length; i++) {
          if (dayDiff(dated[i - 1].date, dated[i].date) >= 10) splitIdx = i;
        }
        const tail = dated.slice(splitIdx);
        if (tail.length >= 7) {
          candidates = tail;
          partialPreviewFallback = true;
        }
      }
    }
  }

  if (!candidates.length) return [];

  // 1) Group consecutive meetings of the exact same team pair within <= 18 days into single ties.
  const ties = [];
  for (const m of candidates) {
    const home = m.home_team || m.home,
      away = m.away_team || m.away;
    const a = teamKey(home),
      b = teamKey(away);
    const pKey = [a, b].sort().join("|");
    const placeholder =
      isPlaceholderName(home.name) || isPlaceholderName(away.name);
    const existing = !placeholder
      ? ties.find(
          (t) =>
            !t.placeholder &&
            t.pairKey === pKey &&
            dayDiff(t.lastDate, m.date) <= 18,
        )
      : null;
    if (existing) {
      existing.games.push({ match: m, home, away, a, b });
      if (m.date > existing.lastDate) existing.lastDate = m.date;
      continue;
    }
    ties.push({
      pairKey: pKey,
      a,
      b,
      placeholder,
      games: [{ match: m, home, away, a, b }],
      firstDate: m.date,
      lastDate: m.date,
    });
  }
  if (ties.some((t) => t.games.length > 3)) return [];

  // 2) Assign topological elimination depth from the end backwards on real-team ties:
  //    depth(T) = 0 if no later tie shares a club with T, else 1 + max(depth(later)).
  //    Placeholder ties ('Winner QF 1 vs Winner QF 2') sit at depth -1 if strictly after real depth-0 ties,
  //    or at depth 0 if on the same matchday window (<= 3 days) as real depth-0 ties.
  const realTies = ties.filter((t) => !t.placeholder);
  const phTies = ties.filter((t) => t.placeholder);
  if (!realTies.length) return [];

  const depth = new Map();
  // Sort descending by firstDate so every later tie's depth is known before earlier ties.
  const desc = [...realTies].sort(
    (x, y) =>
      y.firstDate.localeCompare(x.firstDate) ||
      y.pairKey.localeCompare(x.pairKey),
  );
  for (const tie of desc) {
    let maxNext = -1;
    const nextTies = [];
    for (const later of desc) {
      if (later === tie || later.firstDate <= tie.firstDate) continue;
      if (
        later.a === tie.a ||
        later.b === tie.a ||
        later.a === tie.b ||
        later.b === tie.b
      ) {
        nextTies.push(later);
        const d = depth.get(later) ?? 0;
        if (d > maxNext) maxNext = d;
      }
    }
    // Strict elimination invariant: at most ONE of {tie.a, tie.b} may ever play a later tie!
    // (In a round-robin split pool like Veikkausliiga / Besta deild, BOTH teams keep playing -> rejected!)
    const aAdvances = nextTies.some((n) => n.a === tie.a || n.b === tie.a);
    const bAdvances = nextTies.some((n) => n.a === tie.b || n.b === tie.b);
    if (aAdvances && bAdvances) return [];
    depth.set(tie, maxNext + 1);
  }

  // Align unfinished sibling branches whose next round is still a placeholder (e.g. QF 3 & QF 4 on Nov 2
  // whose successor is 'Winner QF 3 vs Winner QF 4' on Nov 16, while QF 1 & QF 2 already feed SF 1 on Nov 16):
  // a depth-0 tie sitting >= 5 days before the latest depth-0 tie and within <= 4 days of a depth-d tie joins depth d.
  const maxD0Date = realTies
    .filter((t) => depth.get(t) === 0)
    .reduce((mx, t) => (t.firstDate > mx ? t.firstDate : mx), "");
  if (maxD0Date) {
    for (const tie of realTies) {
      if (depth.get(tie) !== 0 || dayDiff(tie.firstDate, maxD0Date) < 5)
        continue;
      const peer = realTies.find(
        (other) =>
          depth.get(other) > 0 && dayDiff(tie.firstDate, other.firstDate) <= 4,
      );
      if (peer) depth.set(tie, depth.get(peer));
    }
  }

  const maxDepth = Math.max(...depth.values());
  const byDepth = Array.from({ length: maxDepth + 1 }, (_, idx) =>
    realTies.filter((t) => depth.get(t) === maxDepth - idx),
  );

  // Place placeholder ties cleanly: same window (<= 3d) as depth-0 -> join last wave; strictly later -> split into
  // consecutive waves whenever adjacent placeholder dates are > 4 days apart (e.g. MLS SF + Final placeholders).
  if (phTies.length) {
    const lastRealWave = byDepth.at(-1);
    const lastRealDate = lastRealWave.reduce(
      (mx, t) => (t.lastDate > mx ? t.lastDate : mx),
      "",
    );
    const sameWindow = phTies.filter(
      (t) => dayDiff(lastRealDate, t.firstDate) <= 3,
    );
    const laterPh = phTies
      .filter((t) => dayDiff(lastRealDate, t.firstDate) > 3)
      .sort(
        (x, y) =>
          x.firstDate.localeCompare(y.firstDate) ||
          x.pairKey.localeCompare(y.pairKey),
      );
    if (sameWindow.length) lastRealWave.push(...sameWindow);
    if (laterPh.length) {
      const phWaves = [[laterPh[0]]];
      for (let i = 1; i < laterPh.length; i++) {
        const prevWave = phWaves.at(-1);
        if (dayDiff(prevWave.at(-1).firstDate, laterPh[i].firstDate) > 4) {
          phWaves.push([laterPh[i]]);
        } else {
          prevWave.push(laterPh[i]);
        }
      }
      byDepth.push(...phWaves);
    }
  }

  const waves = byDepth.filter((w) => w.length > 0);
  // A single postponed fixture after the last regular round cannot prove a playoff.
  if (
    waves.length === 1 &&
    (waves[0].length !== 1 || waves[0][0].games.length < 2)
  )
    return [];

  // Allow an initial play-in / Wild Card wave (e.g. MLS 2 Wild Card ties feeding into 8 Round-1 ties).
  let playInWave = null;
  let mainWaves = waves;
  if (waves.length >= 3 && waves[0].length < waves[1].length) {
    const w1Teams = new Set();
    for (const t of waves[1])
      if (!t.placeholder) {
        w1Teams.add(t.a);
        w1Teams.add(t.b);
      }
    const validPlayIn = waves[0].every(
      (t) => !t.placeholder && w1Teams.has(t.a) !== w1Teams.has(t.b),
    );
    if (!validPlayIn) return [];
    playInWave = waves[0];
    mainWaves = waves.slice(1);
  }

  // Main waves must strictly narrow down to <= 2 ties (final or 2 semi-finals).
  if (
    partialPreviewFallback &&
    (mainWaves.length < 3 || mainWaves.at(-1).length !== 1)
  )
    return [];
  if (mainWaves.at(-1).length > 2) return [];
  for (let i = 1; i < mainWaves.length; i++) {
    if (mainWaves[i].length >= mainWaves[i - 1].length) {
      return [];
    }
  }

  // Map waves to canonical knockout stages from the end backwards.
  const lastWave = mainWaves.at(-1);
  const lastIsSemi =
    lastWave.length === 2 ||
    lastWave.some((t) =>
      /\bqf\b/i.test(t.games[0].home.name + " " + t.games[0].away.name),
    );
  const endIdx = STAGE_ORDER.indexOf(lastIsSemi ? "semi" : "final");
  const startIdx = endIdx - (mainWaves.length - 1);
  if (startIdx < 0) return [];

  const result = [];
  if (playInWave && startIdx > 0) {
    const playInStage = STAGE_ORDER[startIdx - 1];
    for (const tie of playInWave) {
      result.push(
        buildDomesticTie(`dom:playin:${tie.pairKey}`, playInStage, tie.games),
      );
    }
  }
  mainWaves.forEach((wave, wi) => {
    const stage = STAGE_ORDER[startIdx + wi];
    const isSeries = wave.some((t) => t.games.length === 3);
    for (const tie of wave) {
      result.push(
        buildDomesticTie(`dom:${stage}:${tie.pairKey}`, stage, tie.games, {
          isSeries,
          competitionId: options.competitionId,
        }),
      );
    }
  });
  if (partialPreviewFallback && !buildKnockoutBracket(result).connected)
    return [];
  return result;
}

function byPrefix(items) {
  const groups = new Map();
  for (const it of items) {
    if (!groups.has(it.prefix)) groups.set(it.prefix, []);
    groups.get(it.prefix).push(it);
  }
  return groups;
}

/** Inference keeps undated games with their named run. Assembly separates them at unknown gaps. */
function chronologicalRuns(items, keepUndated = false) {
  const runs = [];
  for (const it of items.sort(gameOrder)) {
    const current = runs.at(-1);
    const prev = current?.at(-1).match.date;
    const date = it.match.date;
    if (
      !current ||
      ((!keepUndated || (prev && date)) && dayDiff(prev, date) >= 45)
    )
      runs.push([it]);
    else current.push(it);
  }
  return runs;
}

/** One tie for each pair of clubs in the same round of this run or named bracket. */
function namedTies(scope, items, competitionId) {
  const groups = new Map();
  for (const it of items) {
    const key = `dom:${scope}:${it.stage}:${[it.a, it.b].sort().join("|")}`;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(it);
  }
  const ties = [];
  for (const [key, games] of groups) {
    const tie = buildDomesticTie(key, games[0].stage, games, { competitionId });
    if (tie) ties.push(tie);
  }
  return ties;
}

/** Attach unlabelled playoff matches (e.g. Championship 2nd SF, Liga MX 2nd SF & return legs)
 *  locally within each named knockout run (scoped by prefix and chronological window). */
function attachUnlabelledPlayoffMatches(namedItems, cleanMatches, rounds) {
  const runs = [...byPrefix(namedItems).values()].flatMap((items) =>
    chronologicalRuns(items, true),
  );
  const namedIds = new Set(namedItems.map((it) => it.match.id));
  const usedExtraIds = new Set();
  const allExtra = [];

  for (const items of runs) {
    const prefix = items[0].prefix;
    const dated = items
      .map((it) => it.match.date)
      .filter(Boolean)
      .sort();
    if (!dated.length) continue;
    const minNoon = noon(dated[0]) - 5 * DAY;
    const maxNoon = noon(dated.at(-1)) + 21 * DAY;

    const stageByTeam = new Map();
    const stageWindows = new Map();
    function recordStage({ a, b, stage }) {
      for (const team of [a, b]) {
        if (!stageByTeam.has(team)) stageByTeam.set(team, new Set());
        stageByTeam.get(team).add(stage);
      }
    }
    for (const it of items) {
      recordStage(it);
      const d = it.match.date || "";
      if (d) {
        const w = stageWindows.get(it.stage) || { min: d, max: d };
        if (d < w.min) w.min = d;
        if (d > w.max) w.max = d;
        stageWindows.set(it.stage, w);
      }
    }

    const unlabelled = cleanMatches
      .filter((m) => {
        if (
          namedIds.has(m.id) ||
          usedExtraIds.has(m.id) ||
          roundOf(m, rounds) ||
          !m.date
        )
          return false;
        const t = noon(m.date);
        return Number.isFinite(t) && t >= minNoon && t <= maxNoon;
      })
      .sort(fixtureOrder);

    const runExtra = [];
    for (const m of unlabelled) {
      const game = nativeGame(m);
      const { a, b } = game;
      const attach = (stage) => {
        const item = { ...game, stage, prefix };
        runExtra.push(item);
        usedExtraIds.add(m.id);
        recordStage(item);
      };
      const stagesA = stageByTeam.get(a),
        stagesB = stageByTeam.get(b);
      if (!stagesA && !stagesB) continue;

      // 1) If this exact pair already exists in a named OR previously inferred stage of this run within <= 14 days, attach as its return leg.
      const samePair = [...items, ...runExtra].find(
        (it) =>
          ((it.a === a && it.b === b) || (it.a === b && it.b === a)) &&
          dayDiff(it.match.date, m.date) <= 14,
      );
      if (samePair) {
        attach(samePair.stage);
        continue;
      }

      // 2) If both teams already played in the same earlier stage of this run (e.g. both won QF -> SF), place in next stage!
      const sharedStages =
        stagesA && stagesB ? [...stagesA].filter((s) => stagesB.has(s)) : [];
      const maxSharedIdx = sharedStages.reduce(
        (best, s) => Math.max(best, STAGE_ORDER.indexOf(s)),
        -1,
      );
      if (maxSharedIdx >= 0 && maxSharedIdx + 1 < STAGE_ORDER.length) {
        const nextStage = STAGE_ORDER[maxSharedIdx + 1];
        const latestShared = Math.max(
          ...[...items, ...runExtra]
            .filter(
              (it) =>
                it.stage === STAGE_ORDER[maxSharedIdx] &&
                (it.a === a || it.a === b || it.b === a || it.b === b),
            )
            .map((it) => noon(it.match.date)),
        );
        if (
          Number.isFinite(latestShared) &&
          noon(m.date) > latestShared &&
          noon(m.date) - latestShared <= 21 * DAY
        ) {
          attach(nextStage);
          continue;
        }
      }

      // 3) If one team plays in a later stage of this run (e.g. Championship final) and this match sits
      //    within 5 days of an existing preceding stage window (e.g. 1/2), attach it to that stage!
      const laterStageIdx = Math.min(
        ...[...(stagesA || []), ...(stagesB || [])]
          .map((s) => STAGE_ORDER.indexOf(s))
          .filter((i) => i > 0),
      );
      if (Number.isFinite(laterStageIdx)) {
        const prevStage = STAGE_ORDER[laterStageIdx - 1];
        const win = stageWindows.get(prevStage);
        if (
          win &&
          noon(m.date) >= noon(win.min) - 5 * DAY &&
          noon(m.date) <= noon(win.max) + 5 * DAY
        ) {
          attach(prevStage);
        }
      }
    }
    allExtra.push(...runExtra);
  }
  return [...namedItems, ...allExtra];
}

/** Split unprefixed brackets by gaps of at least 45 days, then by disjoint team sets. */
function splitUnprefixedTies(items, competitionId) {
  const chronoRuns = chronologicalRuns(items);
  const out = [];
  chronoRuns.forEach((run, rIdx) => {
    const ties = namedTies(rIdx, run, competitionId);
    if (!ties.length) return;
    // Connected components split for disjoint brackets (e.g. Serie B promotion Play-offs + relegation Play-out,
    //    both once finished and while Promotion is still in 1/4+1/2 before its own final is scheduled).
    const isFinal = (t) => t.roundName === STAGE_ROUND_NAME.final;
    if (ties.length > 1 && ties.some(isFinal)) {
      const clubs = new Map(
        ties.map((t) => [t, [teamName(t.home), teamName(t.away)]]),
      );
      const visited = new Set();
      const components = [];
      for (const tie of ties) {
        if (visited.has(tie.key)) continue;
        const comp = [],
          queue = [tie];
        visited.add(tie.key);
        while (queue.length) {
          const cur = queue.shift();
          comp.push(cur);
          for (const other of ties) {
            if (visited.has(other.key)) continue;
            if (clubs.get(cur).some((tn) => clubs.get(other).includes(tn))) {
              visited.add(other.key);
              queue.push(other);
            }
          }
        }
        components.push(comp);
      }
      if (components.length > 1) {
        const isRealFinalOnly = (comp) =>
          comp.every(
            (t) =>
              isFinal(t) &&
              !isPlaceholderName(t.home) &&
              !isPlaceholderName(t.away),
          );
        const otherStage = (t) => !isFinal(t);
        const multiStageWithFinal = components.filter(
          (c) => c.some(isFinal) && c.some(otherStage),
        );
        const standaloneFinals = components.filter(isRealFinalOnly);
        if (multiStageWithFinal.length > 1) {
          const groups = components.sort(
            (a, b) => b.length - a.length || dateOrder(a[0], b[0]),
          );
          groups.forEach((comp, ci) => {
            out.push({
              id: `run-${rIdx}-comp-${ci}`,
              label: ci === 0 ? "Play-offs" : "Barrage",
              matches: comp,
            });
          });
          return;
        }
        if (standaloneFinals.length > 0 && ties.some(otherStage)) {
          const standaloneSet = new Set(standaloneFinals);
          const mainTies = components
            .filter((c) => !standaloneSet.has(c))
            .flat();
          out.push({
            id: `run-${rIdx}-comp-0`,
            label: "Play-offs",
            matches: mainTies,
          });
          standaloneFinals.forEach((comp, si) => {
            out.push({
              id: `run-${rIdx}-comp-${si + 1}`,
              label: "Barrage",
              matches: comp,
            });
          });
          return;
        }
      }
    }

    const label =
      chronoRuns.length === 2
        ? rIdx === 0
          ? "Apertura"
          : "Clausura"
        : "Play-offs";
    out.push({
      id: `run-${rIdx}`,
      label,
      matches: ties,
    });
  });
  return out;
}

/**
 * Build one or more domestic championship playoff brackets ready for `<KnockoutBracket />`.
 * Returns `[{ id, label, matches }, ...]`, or `[]` when the edition has no verified knockout playoffs.
 */
export function domesticPlayoffBrackets(matches, rounds = {}, options = {}) {
  const clean = dedupeDomesticMatches(matches, rounds);
  if (!clean.length) return [];

  const namedItems = [];
  for (const match of clean) {
    const parsed = parsePrefixedKnockout(roundOf(match, rounds));
    if (parsed) namedItems.push({ ...nativeGame(match), ...parsed });
  }
  if (namedItems.length) {
    const enriched = attachUnlabelledPlayoffMatches(namedItems, clean, rounds);
    const brackets = [];
    for (const [prefix, items] of byPrefix(enriched)) {
      if (prefix) {
        const ties = namedTies(prefix, items, options.competitionId);
        if (ties.length)
          brackets.push({
            id: normalizeText(prefix) || "playoffs",
            label: prefix,
            matches: ties,
          });
      } else
        brackets.push(...splitUnprefixedTies(items, options.competitionId));
    }
    // When one half of a two-tournament season is unprefixed ("Play-offs") and the other is prefixed
    // ("Clausura" or "Apertura", e.g. Argentina 2026), infer the complementary label cleanly.
    if (brackets.length === 2) {
      const labels = brackets.map((b) => String(b.label || "").toLowerCase());
      const poIdx = labels.indexOf("play-offs");
      if (poIdx !== -1) {
        const other = labels[1 - poIdx];
        if (other === "clausura")
          brackets[poIdx] = {
            ...brackets[poIdx],
            id: "apertura",
            label: "Apertura",
          };
        else if (other === "apertura")
          brackets[poIdx] = {
            ...brackets[poIdx],
            id: "clausura",
            label: "Clausura",
          };
      }
    }
    return brackets;
  }

  const inferred = reconstructUnlabelledPlayoffTies(clean, rounds, options);
  if (!inferred.length) return [];
  return [{ id: "playoffs", label: "Play-offs", matches: inferred }];
}

/** Fast check for whether a domestic league edition has verified knockout playoff matches. */
export function hasDomesticPlayoffs(matches, rounds = {}, options = {}) {
  return domesticPlayoffBrackets(matches, rounds, options).length > 0;
}
