import { readFile } from "node:fs/promises";
import { join } from "node:path";

// A family of its own for each file: the drawing takes one file for a family and a weight, the first, and looks in the
// other families for a letter it lacks. Under one name, the « ć » of a name and all of Russian were asked of Google
// Fonts, without a limit of time, and came in another font (docs/audits/2026-12-27/FAILURE_MODES_CARD_FONTS.md).
const FONTS = [
  ["Inter", "inter-latin-400-normal", 400],
  ["Inter", "inter-latin-700-normal", 700],
  ["Inter Latin Ext", "inter-latin-ext-400-normal", 400],
  ["Inter Latin Ext", "inter-latin-ext-700-normal", 700],
  ["Inter Cyrillic", "inter-cyrillic-400-normal", 400],
  ["Inter Cyrillic", "inter-cyrillic-700-normal", 700],
];

// Next traces the files for both routes. The working directory is the
// site's folder in production or dashboard/ in local development.
async function readFont(file) {
  for (const folder of ["src/server/fonts", "frontend/src/server/fonts"]) {
    try {
      return await readFile(join(process.cwd(), folder, `${file}.woff`));
    } catch {}
  }
  throw new Error(`font ${file} not found`);
}

export function createCardFontLoader() {
  let fonts;
  return () => {
    fonts ??= Promise.all(
      FONTS.map(async ([name, file, weight]) => ({
        name,
        weight,
        style: "normal",
        data: await readFont(file),
      })),
    ).catch((error) => {
      fonts = null;
      throw error;
    });
    return fonts;
  };
}
