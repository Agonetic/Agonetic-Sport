import test from "node:test";
import assert from "node:assert/strict";
import { installGlobals } from "./support/globals.mjs";
import * as details from "../dashboard/frontend/src/i18n/details-registry.js";
import * as extra from "../dashboard/frontend/src/i18n/extra-registry.js";

test("A dictionary read ahead notifies only the details consumer once it opens", async (t) => {
  const page = { word: "Page" }, account = { word: "Account" };
  const notices = [], pending = Promise.withResolvers();
  let requests = 0;
  t.after(installGlobals({ window: {}, fetch: () => (requests++, pending.promise) }));
  t.after(details.subscribeDetails(() => notices.push("page")));
  t.after(extra.subscribeExtra(() => notices.push("account")));
  details.readDetailsAhead("en-GB");
  details.readDetailsAhead("en");
  assert.equal(details.hasDetailsConsumer(), false);
  pending.resolve({ ok: true, json: async () => page });
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(details.hasDetailsConsumer(), true);
  assert.equal(extra.hasExtraConsumer(), false);
  extra.seedExtraMessages("en", account, { silent: true });
  assert.deepEqual(notices, []);
  assert.equal(await details.loadDetails("en"), page);
  assert.equal(await extra.loadExtraMessages("en"), account);
  assert.equal(requests, 1);
  assert.deepEqual(notices, ["page"]);
});

test("The server takes the fallback even when the browser is reading the same language", async (t) => {
  const { loadDetails, registerFallbackDetails } = await import("../dashboard/frontend/src/i18n/details-registry.js?server");
  const fallback = { word: "Page" }, browser = { word: "Seite" }, pending = Promise.withResolvers();
  t.after(installGlobals({ window: {}, fetch: () => pending.promise }));
  registerFallbackDetails(fallback, { silent: true });
  const result = loadDetails("de-DE");
  delete globalThis.window;
  const server = loadDetails("de");
  pending.resolve({ ok: true, json: async () => browser });
  assert.equal(await result, browser);
  assert.equal(await server, fallback);
});
