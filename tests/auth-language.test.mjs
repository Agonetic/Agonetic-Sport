// The language of the sign-in e-mails: Neon's webhook has no field for it, so the site writes it after the browser's name
// it forwards, for the requests that send an e-mail (backend/account/FAILURE_MODES.md, S10).
//  L1 The language is the page's: the site's cookie, else the browser's, else none (the e-mail is then in English).
//  L2 The other requests of a sign-in go as they are: a session keeps the browser's own name.
//  L3 The body, the address, the cookies and the other headers are those of the visitor's request.
//  L4 A visitor who writes the mark in the browser's name does not choose for the site.
import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { withMailLanguage } from "../dashboard/frontend/src/server/auth-language.js";

const AGENT = "Mozilla/5.0 (iPhone) Safari/605.1", BASE = "https://app.agonetic.com/api/auth/";
const ask = (path, { cookie, accept, agent = AGENT, method = "POST" } = {}) =>
  new Request(BASE + path, {
    method,
    headers: { "content-type": "application/json", origin: "https://app.agonetic.com", ...(agent && { "user-agent": agent }), ...(cookie && { cookie }), ...(accept && { "accept-language": accept }) },
    ...(method === "POST" && { body: '{"email":"person@example.com"}' }),
  });
const SENDING = ["sign-up/email", "email-otp/send-verification-otp", "email-otp/request-password-reset", "forget-password/email-otp", "request-password-reset"];

test("L1, L3: each request that sends an e-mail carries the site's language, and is otherwise the same", async () => {
  for (const path of SENDING) {
    const sent = withMailLanguage(ask(path, { cookie: "a=1; vega.lang=de; b=2", accept: "fr-FR,fr;q=0.9" }));
    assert.equal(sent.headers.get("user-agent"), `${AGENT} AgoneticLang/de`, path);
    assert.deepEqual([sent.url, sent.method, sent.headers.get("cookie"), sent.headers.get("content-type"), await sent.text()], [BASE + path, "POST", "a=1; vega.lang=de; b=2", "application/json", '{"email":"person@example.com"}']);
  }
  const agentOf = (options) => withMailLanguage(ask(SENDING[0], options)).headers.get("user-agent");
  assert.equal(agentOf({ accept: "xx, pt-BR;q=0.9, en;q=0.5" }), `${AGENT} AgoneticLang/pt`);
  assert.equal(agentOf({ cookie: "vega.lang=xx", accept: "it" }), `${AGENT} AgoneticLang/it`);
  assert.equal(agentOf({ cookie: "vega.lang=nl", agent: "" }), "AgoneticLang/nl");
  assert.equal(agentOf({}), AGENT);
});

test("L2: a sign-in, a session, a reset with its code go as they are", () => {
  for (const [path, method] of [["sign-in/email"], ["email-otp/verify-email"], ["email-otp/reset-password"], ["reset-password"], ["sign-out"], ["get-session", "GET"], ["request-password-reset", "GET"]]) {
    const request = ask(path, { cookie: "vega.lang=de", method });
    assert.equal(withMailLanguage(request), request, path);
  }
});

test("L4: a mark already in the browser's name is dropped", () => {
  const sent = withMailLanguage(ask(SENDING[0], { cookie: "vega.lang=es", agent: `AgoneticLang/ru ${AGENT} AgoneticLang/ru` }));
  assert.equal(sent.headers.get("user-agent"), `${AGENT} AgoneticLang/es`);
});

test("the sign-in route gives Neon the marked request, and the code of Neon's calls reads the same mark", async () => {
  const route = await readFile(new URL("../dashboard/frontend/app/api/auth/[...path]/route.js", import.meta.url), "utf8");
  assert.match(route, /auth\s*\.handler\(\)\s*\[method\]\(\s*withMailLanguage\(request\),\s*context,?\s*\)/);
  assert.match(await readFile(new URL("../backend/account/src/auth-mails.mjs", import.meta.url), "utf8"), /AgoneticLang\\\//);
});
