import { readFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { DEFAULT_LANGUAGE, normalizeLanguage } from "./config.js";

const MODULE_DIR = path.dirname(fileURLToPath(import.meta.url));

/** A language's file of `public/i18n/<folder>`, or null. */
export async function readTextsJson(folder, code) {
  const candidates = [
    path.join(process.cwd(), "public/i18n", folder, `${code}.json`),
    path.join(process.cwd(), "frontend/public/i18n", folder, `${code}.json`),
    path.join(
      process.cwd(),
      "dashboard/frontend/public/i18n",
      folder,
      `${code}.json`,
    ),
    path.resolve(MODULE_DIR, "../../public/i18n", folder, `${code}.json`),
  ];
  for (const candidate of candidates) {
    try {
      const raw = await readFile(/*turbopackIgnore: true*/ candidate, "utf8");
      const parsed = JSON.parse(raw);
      if (parsed && typeof parsed === "object") return parsed;
    } catch {}
  }
  return null;
}

export function serverDictionary(folder, french) {
  const cache = new Map([[DEFAULT_LANGUAGE, french]]);
  async function read(code) {
    let loaded;
    try {
      loaded = await readTextsJson(folder, code);
      return loaded || french;
    } finally {
      if (loaded) cache.set(code, loaded);
      else cache.delete(code);
    }
  }
  return async (lang) => {
    const code = normalizeLanguage(lang) || DEFAULT_LANGUAGE;
    if (!cache.has(code)) cache.set(code, read(code));
    return cache.get(code);
  };
}
