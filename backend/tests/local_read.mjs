import { createReader } from "../api/src/db.mjs";
import { createHandler } from "../api/src/handler.mjs";

export function localRead(dsn) {
  const target = new URL(dsn);
  if (!["localhost", "127.0.0.1", "[::1]"].includes(target.hostname) || !/^\/vega_v2_[a-z0-9_]+$/.test(target.pathname))
    throw new Error("a local vega_v2_* test base only");
  const reader = createReader(dsn, { role: "vega_read" });
  const handle = createHandler({ read: reader.read, mediaBase: "https://media.test/", clock: () => Date.now() });
  return { reader, handle };
}
