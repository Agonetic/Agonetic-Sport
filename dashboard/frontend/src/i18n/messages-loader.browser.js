// Browser-only loader for split i18n packs (OPT-5B).
// Fetches static CDN-cached JSON under /i18n/{core,extra}/<lang>.json so non-FR catalogs
// add 0 bytes to `.next/static/chunks/*.js`.
import { textFile } from "./text-file.js";

const loadPack = (folder, code) =>
  typeof fetch === "function"
    ? fetch(textFile(folder, code), { credentials: "same-origin" }).then(
        (res) => (res.ok ? res.json() : null),
      )
    : Promise.resolve(null);

export const loadCorePack = (code) => loadPack("core", code);
export const loadExtraPack = (code) => loadPack("extra", code);
