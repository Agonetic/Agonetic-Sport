import { existsSync, readdirSync } from "node:fs";
import { createRequire } from "node:module";
import os from "node:os";
import path from "node:path";

/** Preserve each runner’s require base, including when PLAYWRIGHT_CORE is relative. */
export function playwright(issuer, label = "playwright-core") {
  const npx = path.join(os.homedir(), ".npm/_npx");
  const roots = [
    process.env.PLAYWRIGHT_CORE,
    ...(existsSync(npx) ? readdirSync(npx).map((d) => path.join(npx, d, "node_modules/playwright-core")) : []),
  ].filter((p) => p && existsSync(path.join(p, "package.json")));
  if (!roots.length) throw new Error(`${label} not found: set PLAYWRIGHT_CORE`);
  return createRequire(issuer)(roots[0]);
}
