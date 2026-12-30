/** Lossless decoding of generated serving tables. Raw JSON stays authoritative. */

// Rows are rebuilt with a function generated once per table, so every row is
// created as one object literal of the same shape. That is an order of
// magnitude faster than adding 40+ dynamic keys one by one on each of the
// ~170k performances of a season. A fallback keeps decoding working where
// code generation is not allowed.
function generated(params, body, fallback) {
  try {
    return new Function(...params, body);
  } catch {
    return fallback;
  }
}
export function rowFactory(keys, dictionaries = {}, constantKeys = []) {
  const fields = keys.map((key, j) => {
    const value = `v[${j}]`;
    return `${JSON.stringify(key)}: ${
      dictionaries[j]
        ? `${value} !== null ? d[${j}][${value}] : ${value}`
        : value
    }`;
  });
  // Season pages store common columns once. Keep their values out of the
  // generated source and create the complete row in its final key order.
  for (const [j, key] of constantKeys.entries())
    fields.push(`${JSON.stringify(key)}: c[${j}]`);
  return generated(
    ["v", "d", "c"],
    `return {${fields.join(",")}};`,
    (v, d, c) => {
      const row = {};
      for (let j = 0; j < keys.length; j++)
        row[keys[j]] = v[j] !== null && d[j] ? d[j][v[j]] : v[j];
      for (let j = 0; j < constantKeys.length; j++) row[constantKeys[j]] = c[j];
      return row;
    },
  );
}
export function decodeTables(payload, { withConstants = false } = {}) {
  if (payload.format !== "orion-packed-tables-v1")
    throw new Error("Format des données indisponible");
  return Object.fromEntries(
    Object.entries(payload.tables).map(([name, table]) => {
      const { keys, dictionaries = {}, missing = {} } = table;
      const constants = (withConstants && table.constants) || {};
      // This SQL metric name invokes a setter on ordinary objects. Construct
      // its rare table through data properties, preserving missing fields too.
      const descriptors = Object.hasOwn(constants, "__proto__")
        ? Object.getOwnPropertyDescriptors(constants)
        : null;
      if (keys.includes("__proto__") || descriptors) {
        return [
          name,
          table.rows.map((values, i) => {
            const entries = [];
            for (const [j, key] of keys.entries()) {
              if (missing[i]?.includes(j)) continue;
              const v = values[j];
              entries.push([
                key,
                v !== null && dictionaries[j] ? dictionaries[j][v] : v,
              ]);
            }
            const row = Object.fromEntries(entries);
            return descriptors
              ? Object.defineProperties(row, descriptors)
              : Object.assign(row, constants);
          }),
        ];
      }
      const constantKeys = Object.keys(constants),
        constantValues = constantKeys.map((key) => constants[key]),
        make = rowFactory(keys, dictionaries, constantKeys),
        rows = table.rows,
        out = new Array(rows.length);
      for (let i = 0; i < rows.length; i++) {
        const absent = missing[i];
        if (!absent?.length) {
          out[i] = make(rows[i], dictionaries, constantValues);
          continue;
        }
        const row = {};
        for (let j = 0; j < keys.length; j++) {
          if (absent.includes(j)) continue;
          const value = rows[i][j];
          row[keys[j]] =
            value !== null && dictionaries[j] ? dictionaries[j][value] : value;
        }
        out[i] = Object.assign(row, constants);
      }
      return [name, out];
    }),
  );
}
