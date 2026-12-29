import { createHash } from "node:crypto";
import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";

/** A short mark of what the text files hold: it changes with any of them, and only then. */
export function textsVersion(directory) {
  const hash = createHash("sha256");
  for (const folder of readdirSync(directory).sort())
    for (const file of readdirSync(path.join(directory, folder)).sort())
      hash
        .update(`${folder}/${file}\n`)
        .update(readFileSync(path.join(directory, folder, file)));
  return hash.digest("hex").slice(0, 10);
}
