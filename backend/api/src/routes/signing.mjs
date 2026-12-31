/**
 * « S'il signe là » (backend/vega/signing.py; docs/FAILURE_MODES_SIGNING.md).
 *
 * GET /api/forecasts/signing?player= — a player at each club of the five big leagues but his own: the logit of his chance of
 *   being a regular there (`z`, before the fee: `fee` moves it), what he would do per 90 minutes (`to`: expected, low, high,
 *   in the order of `stats`), what he does today (`now`), the strongest club where he would start at his value (`best`), how
 *   the past forecasts turned out (`record`) and the largest past transfers with what was said before them (`past`).
 *   `player` null when he has not played enough league football in a year, or keeps goal. `ideas`: whom to look at next.
 * GET /api/forecasts/signing?player=&club= — one of these transfers: the past ones nearest to it (`near`), and the hundred
 *   playing shares of each chance its price can give (`dots`).
 * GET /api/forecasts/signing-example[?club=] — the same two for one player the site chooses: the dearest who plays outside the
 *   five leagues. It takes no player: it is open to all, the rest belongs to a plan (dashboard/shared/plan-access.js).
 */
import { createDataVersions } from "../data-versions.mjs";
import { reject, validateParams } from "../http.mjs";
import { isWinter, logit, percent, price, translate } from "../signing.mjs";

const PLAYER = /^p_(?:[A-Za-z0-9]{6}|v\d{7})$/, TEAM = /^t_(?:[A-Za-z0-9]{6}|v\d{7})$/;
const STATS = ["goals", "shots", "box_touches", "key_passes", "assists", "dribbles", "passes", "final_third_passes", "tackles", "interceptions"];
/** What each line is read on, the first the page's axis. */
const SHOWN = {
  A: ["goals", "shots", "box_touches", "key_passes", "dribbles", "passes", "tackles"],
  M: ["key_passes", "assists", "goals", "shots", "passes", "tackles", "interceptions"],
  D: ["passes", "final_third_passes", "tackles", "interceptions", "key_passes", "goals"],
};
export const TOP_FEE = 80; // the dearest price the page offers, in millions of euros
const USUAL_FEE = 15;
const NEAREST = 7, PAST = 8;
const put = (o, k, v) => (v === null || v === undefined ? o : ((o[k] = v), o));
const round = (v, d) => Math.round(v * 10 ** d) / 10 ** d;
const sliderFee = (fee) => fee.map((v) => round(v, 4));
const sliderLogit = (z) => round(z, 3);
const share = (v) => Math.min(100, Math.round(100 * v));

const READS = ["api.signing_models", "api.signing_runs", "api.signing_players", "api.signing_clubs", "api.signing_arrivals",
  "api.signing_price_samples", "api.player_market_values"];
const SPEC = { family: "signing", reads: [...READS, "api.internal_id"], ttl: 600 };

const PLAYER_ROW = `SELECT p.* FROM api.signing_players p WHERE p.player_key = api.internal_id('player', $1)`;
/** The dearest player of each club outside the five leagues, the dearest of them first: he is the example. `among`: of whom. */
const IDEAS = 9;
const outside = "NOT r.data->'league' <@ (SELECT jsonb_agg(DISTINCT c.data->'league') FROM api.signing_clubs c)";
const keyAndPrice = `SELECT r.player_key, r.team_key, r.market_value_eur, r.data->>'elo' AS elo
  FROM api.signing_players r WHERE ${outside}`;
// The ninth club's current price is a lower bound, even if a former
// suggestion moved or fell out of the ranking. A player who can reach it
// must have an observation at least that high. Include ties and older
// observations, then rank by the latest admissible price only. Bound the
// work before deduplication and fall back inside the same snapshot.
const observations = 8192, candidates = 2048;
// This matches signing_price_range. A lower floor uses the exhaustive
// branch, so the index cutoff never decides who qualifies for the ranking.
// Read in index order. Otherwise a merge against disputed identities can
// walk the entire price history by player. Overflow always ranks everyone.
const indexedFrom = 25_000_000;
const possibleRows = `WITH floor_price AS MATERIALIZED (
    SELECT max(market_value_eur) AS price FROM api.signing_price_samples
    GROUP BY team_key ORDER BY price DESC NULLS LAST OFFSET ${IDEAS-1} LIMIT 1
  ), prices AS MATERIALIZED (
    SELECT v.player_id FROM api.player_market_values v
    WHERE (SELECT price FROM floor_price) >= ${indexedFrom}::float8
      AND v.value_eur >= ${indexedFrom}::float8 AND v.value_eur >= (SELECT price FROM floor_price)
    ORDER BY v.value_eur DESC, v.player_id DESC
    LIMIT ${observations+1}
  ), pool AS MATERIALIZED (
    SELECT DISTINCT player_id FROM prices LIMIT ${candidates+1}
  ), proof AS MATERIALIZED (
    SELECT (SELECT count(*) FROM prices)<=${observations}
      AND (SELECT count(*) FROM pool) BETWEEN ${IDEAS} AND ${candidates} AS enough
  )
  SELECT p.* FROM pool k
  CROSS JOIN LATERAL (${keyAndPrice} AND r.player_key=k.player_id OFFSET 0) p
  WHERE (SELECT enough FROM proof)
  UNION ALL
  SELECT all_rows.* FROM (${keyAndPrice} OFFSET 0) all_rows
  WHERE NOT (SELECT enough FROM proof)`;
const ideaRows = (among) => {
  const rows = among ? `SELECT r.* FROM api.signing_players r WHERE ${among}${outside}` : possibleRows;
  const order = `x.market_value_eur DESC NULLS LAST, (${among ? "x.data->>'elo'" : "x.elo"})::float8 DESC, x.player_key`;
  const ranked = `SELECT x.* FROM (
    SELECT DISTINCT ON (p.team_key) p.* FROM (${rows}) p
    ORDER BY p.team_key, p.market_value_eur DESC NULLS LAST, p.player_key) x
  ORDER BY ${order} LIMIT ${IDEAS}`;
  return among ? ranked : `SELECT p.* FROM (${ranked}) x
    CROSS JOIN LATERAL (SELECT r.* FROM api.signing_players r WHERE r.player_key=x.player_key OFFSET 0) p
    ORDER BY ${order}`;
};
/** Among all, the last value of each of thousands of players is read, a page of the disk at a time: among those the worker kept
 * beside the model when it wrote the day (`dearest`), a hundred pages. Nine clubs found among them are the nine dearest. */
const IDEA_ROWS = ideaRows(`r.player_key = ANY(ARRAY(SELECT jsonb_array_elements_text(m.payload->'ideas'->'players')::integer
      FROM api.signing_models m JOIN api.signing_runs r ON r.as_of = m.payload->'ideas'->>'asOf')) AND `), EVERY_IDEA_ROWS = ideaRows("");
const MODEL = `SELECT m.id, m.payload, r.as_of FROM api.signing_models m CROSS JOIN api.signing_runs r ORDER BY m.id DESC LIMIT 1`;

const person = (r) => put({ id: r.player_id, name: r.name }, "imageUrl", r.image_url);
const club = (id, name, image) => put({ id, name }, "imageUrl", image);

/** A past arrival as the page shows it. `share`: of the club's league minutes until its season's end, in %. */
const arrival = (r) => put(put({ player: person(r), from: club(r.from_id, r.from_name, r.from_image_url), to: club(r.team_id, r.team, r.team_image_url),
  openedOn: r.opened_on, share: share(r.share) }, "fee", r.fee), "said", r.said === null ? null : percent(Math.log(r.said / (1 - r.said))));

/** The arrivals chosen by `keys` alone, then named, each in its place: the names and the pictures of years of them were read to show eight. */
const named = (keys) => `SELECT a.* FROM (${keys}) k
  JOIN api.signing_arrivals a ON a.model_id = k.model_id AND a.player_key = k.player_key AND a.team_key = k.team_key AND a.opened_on = k.opened_on
  ORDER BY k.place`;
const KEYS = "a.model_id, a.player_key, a.team_key, a.opened_on";
/** The largest fee of each club in the last two windows forecast, the largest of them first. */
const PAST_SQL = named(`SELECT x.*, row_number() OVER (ORDER BY x.fee DESC NULLS LAST, (c.data->>'elo')::float8 DESC NULLS LAST, x.player_key) AS place FROM (
    SELECT DISTINCT ON (a.team_key) ${KEYS}, a.fee FROM api.signing_arrivals a
    WHERE a.model_id = $1 AND a.said IS NOT NULL
      AND a.opened_on IN (SELECT DISTINCT w.opened_on FROM api.signing_arrivals w WHERE w.model_id = $1 AND w.said IS NOT NULL ORDER BY 1 DESC LIMIT 2)
    ORDER BY a.team_key, a.fee DESC NULLS LAST, a.before_share DESC, a.player_key) x
  LEFT JOIN api.signing_clubs c ON c.team_key = x.team_key
  ORDER BY place LIMIT ${PAST}`);
/** The nearest arrivals of his line: the same chance first, then the same playing time, age and step up. One a player among the
 * sixty nearest, never the one shown ($8). */
const NEAR_SQL = named(`SELECT o.* FROM (SELECT DISTINCT ON (n.player_key) n.* FROM (
    SELECT ${KEYS}, row_number() OVER (ORDER BY power(a.logit - $3::float8, 2) * 25 + power(a.before_share - $4::float8, 2) * 13.7 + power((a.age - $5::float8) / 4, 2)
      + power(a.gap - $6::float8, 2) * 0.27 + CASE WHEN (extract(month FROM a.opened_on::date) = 1) = $7::boolean THEN 0 ELSE 0.64 END, a.player_key, a.opened_on DESC) AS place
    FROM api.signing_arrivals a WHERE a.model_id = $1 AND a.line = $2 ORDER BY place LIMIT 60) n
    WHERE n.player_key <> $8 ORDER BY n.player_key, n.place) o ORDER BY o.place LIMIT ${NEAREST}`);

async function wanted(read, params, example) {
  validateParams(params, example ? ["club"] : ["player", "club"]);
  const id = params.get("player"), to = params.get("club");
  if ((!example && !PLAYER.test(id ?? "")) || (to !== null && !TEAM.test(to))) reject(400, "Paramètre invalide.");
  // Fewer than nine: no day written with them yet, or some have left. All the players are looked through, as before.
  const dearest = async () => { const rows = await read(IDEA_ROWS); return rows.length < IDEAS ? read(EVERY_IDEA_ROWS) : rows; };
  const [[model], ideas, [asked]] = await Promise.all([read(MODEL), example || to === null ? dearest() : [], example ? [] : read(PLAYER_ROW, [id])]);
  if (!model) reject(404, "Donnée indisponible.");
  return { model, row: example ? ideas[0] : asked, ideas, to };
}

/** The leagues, the strongest first by their clubs' mean. */
function leaguesOf(clubs) {
  const leagues = new Map();
  for (const c of clubs) {
    const one = leagues.get(c.competition_id) ?? { id: c.competition_id, name: c.competition, elos: [] };
    leagues.set(one.id, one).get(one.id).elos.push(c.data.elo);
  }
  const mean = ({ elos }) => elos.reduce((a, b) => a + b, 0) / elos.length;
  return [...leagues.values()].sort((a, b) => mean(b) - mean(a)).map(({ id, name }) => ({ id, name }));
}

/** The price the page opens on: his value, by steps of five; without one, a usual price. */
const opening = (value) => (value > 0 ? Math.min(TOP_FEE, 5 * Math.round(value / 5e6)) : USUAL_FEE);

async function everyClub(read, { model, row, ideas }) {
  const winter = isWinter(model.as_of), { payload } = model;
  const answer = { asOf: model.as_of, winter, player: null,
    ideas: ideas.filter((r) => r.player_id !== row?.player_id).slice(0, IDEAS - 1).map((r) => ({ ...person(r), team: r.team })) };
  if (!row) return answer;
  const [clubs, past] = await Promise.all([read(`SELECT c.* FROM api.signing_clubs c WHERE c.team_key <> $1 ORDER BY c.name`, [row.team_key]), read(PAST_SQL, [model.id])]);
  const { data } = row, millions = opening(row.market_value_eur);
  const chances = new Map(clubs.map((c) => [c, logit(payload, data, c.data, winter)]));
  const likely = (c) => Math.min(50, percent(chances.get(c) + price(payload.fee, millions)));
  const [best] = [...clubs].sort((a, b) => likely(b) - likely(a) || b.data.elo - a.data.elo);
  // A stat both his league and every club's publish.
  const stats = SHOWN[data.line].filter((s) => clubs.every((c) => translate(payload, data, c.data, STATS.indexOf(s), winter)));
  const [base, , slope, hinge] = sliderFee(payload.fee);
  return {
    ...answer,
    player: { ...person(row), role: data.role, ...(row.birth_date && { age: Math.floor(data.age) }), share: share(data.share), price: millions,
      team: club(row.team_id, row.team, row.team_image_url) },
    stats,
    now: stats.map((s) => round(data.rates[STATS.indexOf(s)][0], 3)),
    clubs: clubs.map((c) => ({ ...club(c.team_id, c.name, c.image_url), league: c.competition_id, z: sliderLogit(chances.get(c)),
      to: stats.map((s) => translate(payload, data, c.data, STATS.indexOf(s), winter).map((v) => round(v, 3))) })),
    leagues: leaguesOf(clubs),
    best: best?.team_id,
    fee: [base, slope, hinge],
    record: { arrivals: payload.judged, since: payload.since, bars: payload.bars },
    past: past.map(arrival),
  };
}

async function oneClub(read, { model, row, to }) {
  if (!row) reject(404, "Donnée indisponible.");
  const [there] = await read(`SELECT c.* FROM api.signing_clubs c WHERE c.team_id = $1`, [to]);
  if (!there || there.team_key === row.team_key) reject(404, "Donnée indisponible.");
  const winter = isWinter(model.as_of), { payload } = model, { data } = row;
  const z = logit(payload, data, there.data, winter);
  // The neighbours are looked for at a usual price; the player himself is no neighbour of his.
  const near = await read(NEAR_SQL, [model.id, data.line, z + price(payload.fee, USUAL_FEE), data.share, data.age, (there.data.elo - data.elo) / 100, winter, row.player_key]);
  // The page sees rounded inputs. The slope can reverse at €15m, between the two ends of the slider.
  const fee = sliderFee(payload.fee), shown = sliderLogit(z);
  const reach = [0, 15, TOP_FEE].map((millions) => percent(shown + price(fee, millions)));
  const dots = {}, high = Math.max(...reach);
  for (let pc = Math.min(...reach); pc <= high; pc++) dots[pc] = payload.dots[pc];
  return { near: near.map(arrival).sort((a, b) => a.share - b.share), dots };
}

export function createSigningRoute(read, { versioned = createDataVersions(read) } = {}) {
  return async (req, path, params) => {
    const example = path === "/api/forecasts/signing-example";
    if (!example && path !== "/api/forecasts/signing") return undefined;
    return versioned(req, params, SPEC, async (guarded) => {
      const asked = await wanted(guarded, params, example);
      return asked.to === null ? everyClub(guarded, asked) : oneClub(guarded, asked);
    });
  };
}
