// The signings worth looking at. Failure modes: docs/FAILURE_MODES_TOOLS.md § 6.
import { ageOn, isoDate } from "./age.js";

/** Recruter looks for regular outfield players at the selected club this season. */
export const SIGNING_MINUTES = 450;

/** One profile, whether read on its own or with the simulator's estimates. */
export function sheet(data, today) {
  const born = isoDate(data?.birth_date),
    euros = data?.market_value_eur;
  return {
    // Without a price he is left out, not free (SG-4).
    value: euros > 0 ? euros / 1e6 : null,
    age: born ? ageOn(born, today) : null,
  };
}

/** A server from before this parameter returns 400. Only then use the individual reads. */
export async function readCandidates(season, out, ids, ask, today) {
  const url =
    "/api/forecasts/swap?" +
    new URLSearchParams({ season, out, candidates: ids.join(",") });
  let body;
  try {
    body = await ask(url);
  } catch (error) {
    if (error.status === 400) return null;
    throw error;
  }
  const { swaps, sheets } = body;
  if (!sheets.length) throw new Error("No sheet");
  if (
    swaps.length !== ids.length ||
    swaps.some((s, i) => s !== null && s.in.id !== ids[i])
  )
    throw new Error("Incomplete swaps");
  return {
    swaps,
    sheets: Object.fromEntries(sheets.map((s) => [s.id, sheet(s, today)])),
  };
}

/** The best first, then further and further down a ranking: the affordable ones are not at its top. */
export function spaced(rows, count) {
  if (rows.length <= count) return [...rows];
  const head = Math.ceil(count * 0.4),
    rest = count - head,
    out = rows.slice(0, head);
  for (let i = 1; i <= rest; i++)
    out.push(rows[head - 1 + Math.round((i * (rows.length - head)) / rest)]);
  return out;
}

/** Those nobody beats for the price: each brings more than every cheaper one. By price. */
export function frontier(rows) {
  let most = 0;
  return [...rows]
    .sort((a, b) => a.value - b.value || b.gain - a.gain)
    .filter((r) => {
      if (r.gain <= most) return false;
      most = r.gain;
      return true;
    });
}

/** The setting « Âge max », in years: at its end, no limit. */
export const AGES = { least: 18, start: 30, most: 40 };

/** Those within the price and the age asked. With a limit, one whose age nobody knows is left out (SG-9). */
export const affordable = (rows, { budget, age }) =>
  rows.filter(
    (r) =>
      r.value <= budget &&
      (age >= AGES.most || (Number.isFinite(r.age) && r.age <= age)),
  );
