/** The bench is listed too. Load enough games with minutes, in pages of twelve. */
export const RECENT_READ = 12;

export const playedGames = (appearances, matchId) =>
  appearances.filter(
    (a) => a.matchId !== matchId && Number.isFinite(a.minutes) && a.minutes > 0,
  );

/** Pin subsequent pages to the first response. A new publication moves page boundaries, so restart the whole read once. */
export async function readPlayerPages(read, params, options) {
  try {
    return await readPages(read, params, options);
  } catch (error) {
    if (error?.status !== 409 || options.signal?.aborted) throw error;
    return readPages(read, params, options);
  }
}

async function readPages(
  read,
  params,
  { matchId, signal, count, pageLimit = Infinity },
) {
  const first = await read(params, { signal });
  const pages = first?.pagination?.pages;
  if (!Number.isInteger(pages) || pages < 2) return first;
  const data = first.data || first;
  const appearances = [...(data.appearances || [])];
  const generation =
    first.meta?.servedGeneration ||
    first.pagination.generation ||
    first.meta?.generation ||
    params.generation;
  const seen = new Set(appearances.map((a) => a.id).filter(Boolean));
  const result = { ...data, appearances };
  for (
    let page = 2;
    page <= Math.min(pages, pageLimit) &&
    playedGames(appearances, matchId).length < count;
    page += 1
  ) {
    signal?.throwIfAborted?.();
    const next = await read(
      { ...params, ...(generation && { generation }), page },
      { signal, recover: false },
    );
    if (!next) break;
    const more = next.data || next;
    for (const a of more.appearances || []) {
      if (a.id && seen.has(a.id)) continue;
      if (a.id) seen.add(a.id);
      appearances.push(a);
    }
    for (const key of ["competitions", "fixtures", "teams"]) {
      if (!more[key]?.length) continue;
      const rows = new Map((result[key] || []).map((r) => [r.id, r]));
      for (const row of more[key]) if (!rows.has(row.id)) rows.set(row.id, row);
      result[key] = [...rows.values()];
    }
  }
  return { ...first, data: result };
}
