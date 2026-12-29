import { createHash } from "node:crypto";
import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";

/** A short mark of what the text files hold: it changes with any of them, and only then. */
export function textsVersion(directory) {
  const hash = createHash("sha256");
  const entries = (root, select) =>
    readdirSync(root, { withFileTypes: true })
      .filter((entry) => !entry.name.startsWith(".") && select(entry))
      .map((entry) => entry.name)
      .sort();
  for (const folder of entries(directory, (entry) => entry.isDirectory())) {
    const root = path.join(directory, folder);
    for (const file of entries(
      root,
      (entry) => entry.isFile() && entry.name.endsWith(".json"),
    ))
      hash
        .update(`${folder}/${file}\n`)
        .update(readFileSync(path.join(root, file)));
  }
  return hash.digest("hex").slice(0, 10);
}
