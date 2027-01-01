import { ReadRefusal } from "./api.mjs";
import { ToolRefusal } from "./scope.mjs";

// A fixed amount of work even if an upstream cursor cycles or totals change. Never answer from a partial list.
const PAGE_SIZE = 100;
const MAX_PAGES = 20;
const RESTARTS = 2;
const incomplete = () => new ToolRefusal("Liste incomplète ou modifiée pendant la lecture. Réessayer ou préciser la période.");

async function nextPage(read, path, query, first) {
  try {
    return await read(path, query);
  } catch (error) {
    // A missing actor may be optional. A later missing page cannot be mistaken for an empty season.
    if (!first && error instanceof ReadRefusal && error.kind === "not_found") throw incomplete();
    throw error;
  }
}

/**
 * A list of one publication. CloudFront keeps its first page up to a minute, and its next ones name that page's
 * publication: once the data moved on, as they do every minute of a match night, they are refused. The list then starts
 * over with pages one row shorter, which the edge does not hold.
 */
async function ofOnePublication(readAll) {
  for (let size = PAGE_SIZE; ; size--) {
    try {
      return await readAll(size);
    } catch (error) {
      if (!(error instanceof ReadRefusal) || error.kind !== "changed" || size === PAGE_SIZE - RESTARTS) throw error;
    }
  }
}

/** A complete, single-publication summary. A team or competition may occur on more than one page. */
export const actorSeason = (read, kind, query) => ofOnePublication((size) => seasonIn(read, kind, query, size));

async function seasonIn(read, kind, query, size) {
  const values = { fixtures: new Map(), matches: new Map(), appearances: new Map(), teams: new Map(), competitions: new Map() };
  let total, generation, pages;
  for (let page = 1; page <= MAX_PAGES; page++) {
    const { data, pagination: p, meta } = await nextPage(read, "/api/read/" + kind,
      { leagues: "all", detail: "summary", ...query, page, limit: size, generation }, page === 1);
    if (!Array.isArray(data?.fixtures)) throw incomplete();
    const version = meta?.generation ?? p?.generation;
    if (page === 1) {
      if (p?.total == null && data.fixtures.length >= size) throw incomplete();
      total = p?.total ?? data.fixtures.length;
      pages = Math.max(1, Math.ceil(total / size));
      generation = version;
      if (!Number.isSafeInteger(total) || total < 0 || pages > MAX_PAGES || (pages > 1 && !generation)) throw incomplete();
    }
    if (version !== generation || (p?.page ?? page) !== page || (p?.limit ?? size) !== size ||
        (p?.pages ?? pages) !== pages || (p?.total ?? total) !== total ||
        data.fixtures.length !== Math.min(size, total - values.fixtures.size)) throw incomplete();
    for (const [key, items] of Object.entries(values)) {
      for (const row of data[key] ?? []) {
        const id = key === "appearances" ? row.matchId : row.id;
        if (!id || (items.has(id) && key === "fixtures")) throw incomplete();
        items.set(id, row);
      }
    }
    if (page === pages) break;
  }
  if (values.fixtures.size !== total) throw incomplete();
  return Object.fromEntries(Object.entries(values).map(([key, rows]) => [key, [...rows.values()]]));
}

/** The API orders by day and ID. Include the whole day of the last requested fixture before sorting by time.
 * Without a limit, return the whole record for two clubs. */
export const fixtures = (read, query, needed) => ofOnePublication((size) => fixturesIn(read, query, needed, size));

async function fixturesIn(read, query, needed, size) {
  const rows = [], seenIds = new Set(), cursors = new Set();
  let cursor, generation;
  for (let page = 1; page <= MAX_PAGES; page++) {
    const { data, pagination } = await nextPage(read, "/api/fixtures", { ...query, limit: size, cursor }, page === 1);
    const matches = data?.matches;
    if (!Array.isArray(matches) || matches.length > size) throw incomplete();
    if (page === 1) generation = pagination?.generation;
    if (pagination?.generation !== generation) throw incomplete();
    for (const row of matches) {
      if (!row.id || seenIds.has(row.id)) throw incomplete();
      seenIds.add(row.id);
      rows.push(row);
    }
    cursor = pagination?.nextCursor;
    if (!cursor || (needed && rows.length > needed && rows.at(-1).date !== rows[needed - 1].date)) return rows;
    if (!matches.length || cursors.has(cursor)) throw incomplete();
    cursors.add(cursor);
  }
  throw incomplete();
}

export const byKickoff = (order) => (a, b) => {
  const direction = order === "desc" ? -1 : 1;
  return String(a.date).localeCompare(String(b.date)) * direction ||
    Number(Boolean(b.time_utc)) - Number(Boolean(a.time_utc)) ||
    String(a.time_utc).localeCompare(String(b.time_utc)) * direction || String(a.id).localeCompare(String(b.id));
};
