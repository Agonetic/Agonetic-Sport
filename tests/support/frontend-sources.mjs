import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { root } from "./compile.mjs";

// The translation-key scan omits message definitions. The wiki import check includes them.
export function* frontendSources({ skipMessages = false } = {}) {
  function* walk(dir) {
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
      const file = path.join(dir, entry.name);
      if (entry.isDirectory()) {
        if (!skipMessages || entry.name !== "messages") yield* walk(file);
      } else if (/\.(js|jsx|mjs)$/.test(entry.name)) {
        const src = readFileSync(file, "utf8");
        yield { rel: path.relative(root, file), src, client: /^["']use client["']/.test(src.trimStart()) };
      }
    }
  }
  yield* walk(path.join(root, "dashboard/frontend/src"));
  yield* walk(path.join(root, "dashboard/frontend/app"));
}
