import { readdir } from "node:fs/promises";
import { join } from "node:path";

export async function sources(dir) {
  const out = [];
  for (const entry of await readdir(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) out.push(...(await sources(path)));
    else if (/\.(m?js|jsx)$/.test(entry.name)) out.push(path);
  }
  return out;
}
