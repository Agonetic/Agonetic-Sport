// What an analysis tool shows, in the address (docs/FAILURE_MODES_TOOLS.md § 7).
// A text setting can be a list of allowed values, default first.
// A numeric setting has [default, least, most] and optionally a whole-number slider step.

/** The state an address asks for; what is missing or out of bounds is the default. */
export const readState = (shape, params) =>
  Object.fromEntries(
    Object.entries(shape).map(([key, start]) => {
      const raw = params?.get(key);
      if (!Array.isArray(start)) return [key, raw || start];
      if (typeof start[0] === "string")
        return [key, start.includes(raw) ? raw : start[0]];
      const [fallback, min, max, step] = start;
      const n = raw?.trim() ? Number(raw) : NaN;
      const valid =
        n >= min &&
        n <= max &&
        (step === undefined || (Number.isInteger(n) && (n - min) % step === 0));
      return [key, valid ? n : fallback];
    }),
  );

/** The query with this state in it: defaults are left out, other parameters kept. */
export function writeState(shape, state, search) {
  const params = new URLSearchParams(search);
  for (const [key, start] of Object.entries(shape)) {
    const value = state[key];
    params.delete(key);
    if (value !== (Array.isArray(start) ? start[0] : start) && value !== null)
      params.set(key, value);
  }
  const query = params.toString();
  return query && `?${query}`;
}

/** The query without this tool's settings, once it is left (LK-6). */
export const clearState = (shape, search) =>
  writeState(shape, readState(shape, null), search);
