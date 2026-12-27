/**
 * A reserved analysis, worked out by the site's own server for the plans that open it (server/reserved-analyses.js).
 * `question` null: not asked. Its answer is null when the plan does not open it or the server cannot say.
 */
import { useMemo } from "react";
import { useResource } from "./resources.js";
import { compactRankings } from "./similar-rankings.js";

/** A short name for a question, so the same one is not asked twice (FNV-1a, 53 bits). */
function nameOf(text) {
  let a = 0x811c9dc5,
    b = 0x1000193;
  for (let i = 0; i < text.length; i++) {
    const c = text.charCodeAt(i);
    a = Math.imul(a ^ c, 0x01000193);
    b = Math.imul(b ^ c, 0x5bd1e995);
  }
  return `${(a >>> 0).toString(36)}${(b >>> 0).toString(36)}${text.length}`;
}

export async function askAnalysis(kind, body, signal) {
  const response = await fetch(`/api/analyses/${kind}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body,
    cache: "no-store",
    signal,
  });
  if (!response.ok) {
    const error = new Error(`Analyse indisponible (HTTP ${response.status})`);
    error.status = response.status;
    throw error;
  }
  const { data } = await response.json();
  return kind === "similar-profiles" ? compactRankings(data) : data;
}

export function useReservedAnalysis(kind, question) {
  // Both callers keep the same question while the visitor explores its answer.
  const { body, name } = useMemo(() => {
    const body = question ? JSON.stringify(question) : "";
    return { body, name: nameOf(body) };
  }, [question]);
  return useResource(
    `analysis:${kind}:${name}`,
    ({ signal } = {}) => askAnalysis(kind, body, signal),
    Boolean(body),
  );
}
