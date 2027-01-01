// On-demand static JSON glossary loader (#111 / VI-62).
// Serves /i18n/glossary/<lang>.json from public/ with 0 bytes added to client JS chunks.
import { useEffect, useState } from "react";
import { DEFAULT_LANGUAGE, normalizeLanguage } from "./config.js";
import { textFile } from "./text-file.js";

const cache = new Map();
const inflight = new Map();

export function getCachedGlossary(lang) {
  const code = normalizeLanguage(lang) || DEFAULT_LANGUAGE;
  if (code === DEFAULT_LANGUAGE) return null;
  return cache.get(code) || null;
}

export async function loadGlossary(lang) {
  const code = normalizeLanguage(lang) || DEFAULT_LANGUAGE;
  if (code === DEFAULT_LANGUAGE) return null;
  if (cache.has(code)) return cache.get(code);
  if (typeof fetch !== "function" || typeof window === "undefined") return null;
  if (inflight.has(code)) return inflight.get(code);
  const promise = fetch(textFile("glossary", code), {
    credentials: "same-origin",
  })
    .then((res) => (res.ok ? res.json() : null))
    .then((data) => {
      if (data && typeof data === "object" && data.terms) {
        cache.set(code, data);
        return data;
      }
      return null;
    })
    .catch(() => null)
    .finally(() => {
      inflight.delete(code);
    });
  inflight.set(code, promise);
  return promise;
}

export function useGlossary(lang) {
  const code = normalizeLanguage(lang) || DEFAULT_LANGUAGE;
  const [entry, setEntry] = useState(() => ({
    lang: code,
    data: getCachedGlossary(code),
  }));

  useEffect(() => {
    const show = (data) =>
      setEntry((prev) =>
        prev.lang === code && prev.data === data ? prev : { lang: code, data },
      );
    const existing = getCachedGlossary(code);
    show(existing);
    if (code === DEFAULT_LANGUAGE || existing) return;

    let alive = true;
    loadGlossary(code).then((loaded) => {
      if (alive) show(loaded);
    });
    return () => {
      alive = false;
    };
  }, [code]);

  return code === DEFAULT_LANGUAGE || entry.lang !== code ? null : entry.data;
}
