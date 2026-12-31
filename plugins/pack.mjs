// Makes what each store takes from plugins/agonetic-sport (plugins/README.md), and says what is still missing.
//
//   node plugins/pack.mjs <folder>     claude.zip, chatgpt.zip, antigravity.zip
import { execFileSync } from "node:child_process";
import { mkdirSync, readFileSync, rmSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const SOURCE = fileURLToPath(new URL("agonetic-sport/", import.meta.url));
const SHARED = ["README.md", "LICENSE", "assets", "skills"];
export const PACKS = {
  claude: [".claude-plugin", ".mcp.json", ...SHARED],
  chatgpt: ["plugin.json", "mcp.json", ...SHARED],
  antigravity: [".antigravity-plugin", "mcp_config.json", "gemini-extension.json", ...SHARED],
};

/** What only the owner can give before ChatGPT's store takes the plugin. */
export function missing() {
  const { extensions } = JSON.parse(readFileSync(path.join(SOURCE, "plugin.json"), "utf8"));
  return extensions["com.openai"].review.demo_recording_url ? [] : ["chatgpt: the address of the demonstration video (plugin.json, review.demo_recording_url)"];
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const out = path.resolve(process.argv[2] ?? "outputs/plugins");
  mkdirSync(out, { recursive: true });
  for (const [store, files] of Object.entries(PACKS)) {
    const file = path.join(out, `${store}.zip`);
    rmSync(file, { force: true });
    // -X: no owner nor date of this machine.
    execFileSync("zip", ["-q", "-r", "-X", file, ...files], { cwd: SOURCE });
    console.log(file);
  }
  for (const line of missing()) console.log(`missing: ${line}`);
}
