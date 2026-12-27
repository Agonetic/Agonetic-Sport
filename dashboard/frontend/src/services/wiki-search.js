/**
 * Pure search, relevance ranking, and accent-insensitive highlighting for the Agonetic Wiki (/wiki).
 * Kept free of React and server imports so both the interactive client explorer and unit tests share it.
 */

const COMBINING_MARKS = /[\u0300-\u036f]/g;
const PUNCT_SEPARATORS = /[’'`´"«»“”()[\]{},;:!?·•—–\-\u2212\u2260_/\\|+]+/g;

function foldText(value) {
  return String(value ?? "")
    .normalize("NFD")
    .replace(COMBINING_MARKS, "")
    .replace(/œ/gi, "oe")
    .replace(/æ/gi, "ae")
    .toLowerCase();
}

/** Normalize a string for accent-insensitive, case-insensitive matching. */
export function normalizeWikiText(value) {
  return foldText(value)
    .replace(PUNCT_SEPARATORS, " ")
    .replace(/\s+/g, " ")
    .trim();
}

/** Links and searches from before the brand's new name (24 December 2026) still find their entry. */
export function currentWikiTerm(value) {
  return String(value ?? "").replace(/\bvega\b/gi, "agonetic");
}

/** Compact form without spaces or punctuation for shorthand matching (e.g. "xG + xA" -> "xgxa", "ballon d'or" -> "ballondor"). */
export function compactWikiText(value) {
  return compact(normalizeWikiText(value));
}

function compact(normalized) {
  return normalized.replace(/\s+/g, "");
}

/** Split a raw user query into normalized search tokens. */
export function tokenizeWikiQuery(rawQuery) {
  return tokensOf(normalizeWikiText(rawQuery));
}

function tokensOf(normalized) {
  return normalized ? [...new Set(normalized.split(" "))] : [];
}

function fieldHasWord(haystack, token) {
  if (!haystack || !token) return false;
  return ` ${haystack} `.includes(` ${token} `);
}

function fieldHasWordPrefix(haystack, token) {
  if (!haystack || !token) return false;
  return ` ${haystack}`.includes(` ${token}`);
}

function prepareQuery(query) {
  const fullQuery = normalizeWikiText(currentWikiTerm(query));
  return {
    fullQuery,
    compactQuery: compact(fullQuery),
    tokens: tokensOf(fullQuery),
  };
}

function prepareEntry(entry) {
  const title = normalizeWikiText(entry.title);
  const notation = normalizeWikiText(entry.notation);
  const aliases = (entry.aliases || []).map(normalizeWikiText).filter(Boolean);
  const summary = normalizeWikiText(entry.summary);
  const howToRead = normalizeWikiText(entry.howToRead);
  const categoryLabel = normalizeWikiText(entry.categoryLabel);
  const where = normalizeWikiText(entry.where);

  const combined = [
    title,
    notation,
    ...aliases,
    summary,
    howToRead,
    where,
    categoryLabel,
  ]
    .filter(Boolean)
    .join(" ");
  return {
    title,
    notation,
    aliases,
    summary,
    howToRead,
    where,
    categoryLabel,
    combined,
    titleCompact: compact(title),
    notationCompact: compact(notation),
    aliasCompacts: aliases.map(compact),
    combinedCompact: compact(combined),
  };
}

/** Score a single raw entry without retaining it across calls. */
export function rankWikiEntry(entry, query) {
  const prepared = prepareQuery(query);
  return prepared.fullQuery ? scoreEntry(prepareEntry(entry), prepared) : 1;
}

function scoreEntry(
  {
    title,
    notation,
    aliases,
    summary,
    howToRead,
    where,
    categoryLabel,
    combined,
    titleCompact,
    notationCompact,
    aliasCompacts,
    combinedCompact,
  },
  { fullQuery, compactQuery, tokens },
) {
  // Every query token must match somewhere (or match as a compact compound query like "fieldtilt" / "ballondor").
  const allTokensPresent = tokens.every((token) => {
    if (token.length === 1) {
      return (
        fieldHasWord(notation, token) ||
        fieldHasWord(title, token) ||
        aliases.some((alias) => fieldHasWord(alias, token))
      );
    }
    return combined.includes(token);
  });
  const compactWholeMatch =
    compactQuery.length >= 2 &&
    (notationCompact === compactQuery ||
      titleCompact === compactQuery ||
      aliasCompacts.includes(compactQuery) ||
      titleCompact.includes(compactQuery) ||
      aliasCompacts.some((alias) => alias.includes(compactQuery)) ||
      combinedCompact.includes(compactQuery));

  if (!allTokensPresent && !compactWholeMatch) return 0;

  let score = 0;

  // Strong full-query boosts
  if (
    notation === fullQuery ||
    (compactQuery && notationCompact === compactQuery)
  )
    score += 140;
  else if (
    title === fullQuery ||
    (compactQuery && titleCompact === compactQuery)
  )
    score += 130;
  else if (
    aliases.includes(fullQuery) ||
    (compactQuery && aliasCompacts.includes(compactQuery))
  ) {
    score += 115;
  } else if (
    notation.startsWith(fullQuery) ||
    title.startsWith(fullQuery) ||
    (compactQuery &&
      (notationCompact.startsWith(compactQuery) ||
        titleCompact.startsWith(compactQuery)))
  ) {
    score += 95;
  } else if (
    aliases.some(
      (alias, index) =>
        alias.startsWith(fullQuery) ||
        (compactQuery && aliasCompacts[index].startsWith(compactQuery)),
    )
  ) {
    score += 80;
  } else if (title.includes(fullQuery) || notation.includes(fullQuery)) {
    score += 70;
  } else if (aliases.some((alias) => alias.includes(fullQuery))) {
    score += 55;
  } else if (compactWholeMatch && !allTokensPresent) {
    score += 45;
  }

  // Per-token scoring
  for (const token of tokens) {
    if (fieldHasWord(notation, token) || notation === token) score += 40;
    else if (fieldHasWord(title, token)) score += 34;
    else if (
      aliases.some((alias) => alias === token || fieldHasWord(alias, token))
    )
      score += 28;
    else if (
      fieldHasWordPrefix(title, token) ||
      fieldHasWordPrefix(notation, token)
    )
      score += 24;
    else if (aliases.some((alias) => fieldHasWordPrefix(alias, token)))
      score += 20;
    else if (title.includes(token) || notation.includes(token)) score += 16;
    else if (aliases.some((alias) => alias.includes(token))) score += 14;
    else if (summary.includes(token)) score += 10;
    else if (howToRead.includes(token)) score += 7;
    else if (where.includes(token) || categoryLabel.includes(token)) score += 5;
  }

  return Math.max(1, score);
}

/** One search per immutable, localized catalog. Build the index only on the first real query. */
export function createWikiSearch(entries) {
  let index;
  return (query) => {
    const prepared = prepareQuery(query);
    if (!prepared.fullQuery) return entries;
    index ??= entries.map(prepareEntry);
    return index
      .map((fields, position) => ({
        entry: entries[position],
        position,
        score: scoreEntry(fields, prepared),
      }))
      .filter((item) => item.score > 0)
      .sort((a, b) => b.score - a.score || a.position - b.position)
      .map((item) => item.entry);
  };
}

/**
 * Filter entries by category and optional query.
 * - Without query: keeps the curated catalog order.
 * - With query: sorts by relevance score descending, then curated order.
 */
export function filterWikiEntries(
  entries,
  { query = "", category = "all" } = {},
) {
  const list = Array.isArray(entries) ? entries : [];
  const scoped =
    category && category !== "all"
      ? list.filter((entry) => entry.category === category)
      : list;

  return query === "" ? scoped : createWikiSearch(scoped)(query);
}

/** Count how many entries match the current query within each category. */
export function countWikiByCategory(entries, query = "") {
  const matched = filterWikiEntries(entries, { query, category: "all" });
  const counts = { all: matched.length };
  for (const entry of matched) {
    counts[entry.category] = (counts[entry.category] || 0) + 1;
  }
  return counts;
}

function prepareHighlightText(source) {
  // With one-to-one offsets, matches can slice the original string directly.
  // Keep the per-character mapping for marks, contextual Greek sigma, surrogate
  // pairs and length-changing folds such as œ → oe.
  const folded = foldText(source);
  if (
    folded.length === source.length &&
    !/[\p{M}Σ\u{10000}-\u{10ffff}]/u.test(source)
  ) {
    return { norm: folded };
  }

  // Build normalized string with source-index mapping for each normalized character.
  let norm = "";
  const starts = [];
  const ends = [];
  let index = 0;
  for (const ch of source) {
    const start = index;
    const end = index + ch.length;
    index = end;
    const folded = foldText(ch);
    for (const unit of folded) {
      norm += unit;
      starts.push(start);
      ends.push(end);
    }
  }

  return { norm, starts, ends };
}

/**
 * Split `text` into safe highlight segments for React rendering, handling accents and case.
 * Single-character tokens are highlighted only on word boundaries to prevent noisy highlighting.
 */
export function splitHighlightSegments(text, rawQuery) {
  const source = String(text ?? "");
  const tokens = tokenizeWikiQuery(rawQuery);
  if (!source || tokens.length === 0) return [{ text: source, match: false }];

  const { norm, starts, ends } = prepareHighlightText(source);
  const isWordChar = (ch) => Boolean(ch && /[\p{L}\p{N}]/u.test(ch));
  const ranges = [];
  for (const token of tokens) {
    if (!token) continue;
    let pos = norm.indexOf(token);
    while (pos !== -1) {
      const endPos = pos + token.length;
      const wholeWordOnly = token.length === 1;
      const boundaryOk =
        !wholeWordOnly ||
        (!isWordChar(norm[pos - 1]) && !isWordChar(norm[endPos]));
      if (boundaryOk) {
        if (!starts) ranges.push([pos, endPos]);
        else if (starts[pos] != null && ends[endPos - 1] != null)
          ranges.push([starts[pos], ends[endPos - 1]]);
      }
      pos = norm.indexOf(token, pos + 1);
    }
  }

  if (ranges.length === 0) return [{ text: source, match: false }];
  ranges.sort((a, b) => a[0] - b[0] || a[1] - b[1]);

  const merged = [ranges[0]];
  for (let i = 1; i < ranges.length; i += 1) {
    const prev = merged[merged.length - 1];
    const curr = ranges[i];
    if (curr[0] <= prev[1]) {
      prev[1] = Math.max(prev[1], curr[1]);
    } else {
      merged.push(curr);
    }
  }

  const segments = [];
  let cursor = 0;
  for (const [start, end] of merged) {
    if (start > cursor)
      segments.push({ text: source.slice(cursor, start), match: false });
    segments.push({ text: source.slice(start, end), match: true });
    cursor = end;
  }
  if (cursor < source.length) {
    segments.push({ text: source.slice(cursor), match: false });
  }
  return segments;
}
