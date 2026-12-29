// Dedicated peer of assistant-budget.test.mjs. Its parent already reset the isolated account database.
import { createPool, createStore } from "../src/store.mjs";
import { DSN } from "./support.mjs";

const target = new URL(DSN);
if (!["localhost", "127.0.0.1", "[::1]"].includes(target.hostname) || target.pathname !== "/vega_v2_account_test")
  throw new Error("dedicated local account test DB required");
const pool = createPool(DSN, { role: "vega_account" });
const store = createStore({ pool });
process.on("message", async (accountId) => process.send(await store.handle({ command: "askQuestion", accountId })));
process.on("disconnect", () => pool.end());
process.send("ready");
