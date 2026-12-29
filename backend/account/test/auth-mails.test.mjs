// The codes and links of Neon Auth, sent by us (src/auth-mails.mjs): the real front, signed calls, a stand-in for Resend.
// Failure modes: FAILURE_MODES.md, section 15 (S1 to S15).
import { test } from "node:test";
import assert from "node:assert/strict";
import { sign } from "node:crypto";
import { createFrontFromEnv } from "../src/front.mjs";
import { AUTH_MAILS } from "../src/auth-texts.mjs";
import { LANGUAGES } from "../src/billing-texts.mjs";
import { AUTH_URL, NOW, SITE, event, jwksServer, makeKey } from "./support.mjs";

const FROM = "Agonetic Sport <hello@app.example>", SENDER = "Agonetic Sport <noreply@app.example>", TO = "person@example.com", CODE = "482913";
const LINK = "https://ep-test-1234.neonauth.us-east-2.aws.neon.tech/neondb/auth/reset-password/tok-secret?callbackURL=https%3A%2F%2Fapp.example%2Fapi%2Frecuperation&x=1";
const iso = (seconds) => new Date(seconds * 1000).toISOString();
const b64 = (value) => Buffer.from(value).toString("base64url");

/** Neon's call, signed with node:crypto as its documentation says. */
function call(key, payload, { at = NOW, attempt = 1, header = { alg: "EdDSA", typ: "JWS", kid: key.kid }, kid = key.kid, body = JSON.stringify(payload), sent = body, base64 = false, without = [] } = {}) {
  const head = b64(JSON.stringify(header)), signed = `${head}.${b64(`${at * 1000}.${b64(body)}`)}`;
  const headers = {
    "Content-Type": "application/json",
    "Neon-Better-Auth-Signature": `${head}..${sign(null, Buffer.from(signed), key.privateKey).toString("base64url")}`,
    "Neon-Better-Auth-Signature-Kid": kid,
    "Neon-Better-Auth-Timestamp": String(at * 1000),
    "Neon-Better-Auth-Event-Id": payload?.event_id ?? "none",
    "Neon-Better-Auth-Delivery-Attempt": String(attempt),
  };
  for (const name of without) delete headers[name];
  return event("POST", "/account/auth-mail", { headers, body: sent, base64 });
}
const AGENT = "Mozilla/5.0 (iPhone) Safari/605.1";
const otp = (type = "email-verification", more = {}, user = { email: TO }) => ({
  event_id: "550e8400-e29b-41d4-a716-446655440000",
  event_type: "send.otp",
  timestamp: iso(NOW),
  user,
  event_data: { otp_code: CODE, otp_type: type, expires_at: iso(NOW + 300), ip_address: "192.0.2.1", user_agent: `${AGENT} AgoneticLang/fr`, ...more },
});
const link = (type = "forget-password", more = {}) => ({
  ...otp(),
  event_type: "send.magic_link",
  event_data: { link_type: type, link_url: LINK, token: "tok-secret", expires_at: iso(NOW + 3600), user_agent: `${AGENT} AgoneticLang/de`, ...more },
});

/** The front with Resend's two settings alone, unless `env` says otherwise. `answers`: Resend's, in order; the last one stays. */
function open({ answers = [[200, { id: "m" }]], env = {} } = {}) {
  const key = makeKey("k1"), logs = [], sent = [], server = jwksServer(() => [key]);
  const s = { key, logs, sent, server, now: NOW, answers };
  const mailFetch = async (url, { headers, body, signal }) => {
    assert.equal(url, "https://api.resend.com/emails");
    sent.push({ key: headers["idempotency-key"], ...JSON.parse(body) });
    const [status, said, extra] = answers.length > 1 ? answers.shift() : answers[0];
    if (status === 0) throw new Error("network down");
    assert.equal(signal.aborted, false);
    return new Response(JSON.stringify(said), { status, headers: extra });
  };
  s.handler = createFrontFromEnv(
    { VEGA_NEON_AUTH_URL: AUTH_URL, VEGA_SITE_ORIGINS: SITE, VEGA_PASS_KEYS: `k1:${Buffer.alloc(32, 7).toString("base64url")}`, VEGA_PASS_KEY_CURRENT: "k1", VEGA_ACCOUNT_STORE_FUNCTION: "store", VEGA_RESEND_API_KEY: "re_x", VEGA_MAIL_FROM: FROM, ...env },
    { invoke: async () => assert.fail("the store has no part in an e-mail"), fetchJwks: server.fetch, clock: () => s.now, mailFetch, log: (line) => logs.push(line) },
  );
  s.post = async (made) => {
    logs.length = 0;
    const out = await s.handler(made);
    return [out.statusCode, JSON.parse(out.body)?.error?.code ?? null];
  };
  s.lost = () => logs.map((line) => JSON.parse(line)).filter(({ code }) => code === "lost");
  return s;
}

test("a code leaves once, from an address that nobody reads, in the site's language, and says how long it works, not to reply and where to write", async () => {
  const s = open();
  assert.deepEqual(await s.post(call(s.key, otp())), [200, null]);
  assert.equal(s.sent.length, 1);
  const [mail] = s.sent;
  assert.deepEqual([mail.from, mail.to, mail.reply_to], [SENDER, [TO], undefined]);
  assert.ok(mail.subject.startsWith(CODE), mail.subject);
  for (const body of [mail.text, mail.html]) {
    assert.ok(body.includes(CODE));
    assert.match(body, /adresse e-mail/);
    assert.match(body, /5\u00a0?\s?minutes/);
    assert.ok(body.includes("hello@app.example"));
    assert.match(body, /merci de ne pas y répondre/);
  }
  assert.match(mail.html, /^<!doctype html><html lang="fr">/);
  assert.ok(mail.html.includes(`>${CODE}<`), "in one piece, to be copied");
  assert.deepEqual(s.lost(), []);
});

test("a body in base64, as a Function URL may give it, is read as the bytes Neon signed", async () => {
  const s = open();
  assert.deepEqual(await s.post(call(s.key, otp("email-verification", {}, { email: TO, name: "Zoë" }), { base64: true })), [200, null]);
});

test("S1, S2: only Neon's own call, now, sends an e-mail; one that carries its headers and fails is a lost code", async () => {
  const s = open(), other = makeKey("k1"), body = JSON.stringify(otp());
  const refused = {
    "another key": call(other, otp()),
    "a changed body": call(s.key, otp(), { sent: body.replace(TO, "thief@example.com") }),
    "an old call": call(s.key, otp(), { at: NOW - 301 }),
    "a call from the future": call(s.key, otp(), { at: NOW + 301 }),
    "an unknown key": call(s.key, otp(), { kid: "k9" }),
    "another algorithm": call(s.key, otp(), { header: { alg: "none", kid: "k1" } }),
    "a critical header": call(s.key, otp(), { header: { alg: "EdDSA", kid: "k1", crit: ["b64"], b64: false } }),
  };
  for (const [name, made] of Object.entries(refused)) {
    assert.deepEqual(await s.post(made), [400, "SIGNATURE_INVALID"], name);
    assert.equal(s.lost().length, 1, name);
  }
  for (const name of ["Neon-Better-Auth-Signature", "Neon-Better-Auth-Signature-Kid", "Neon-Better-Auth-Timestamp"]) {
    assert.deepEqual(await s.post(call(s.key, otp(), { without: [name] })), [400, "SIGNATURE_INVALID"], name);
    assert.deepEqual(s.lost(), [], name);
  }
  assert.equal((await s.post(event("GET", "/account/auth-mail")))[0], 404);
  assert.equal(s.sent.length, 0);
});

test("S3: the key set out of reach asks Neon for another try, and is a loss at the last one", async () => {
  const s = open();
  s.server.fail = true;
  assert.deepEqual(await s.post(call(s.key, otp())), [503, "AUTH_UNAVAILABLE"]);
  assert.deepEqual(s.lost(), []);
  assert.deepEqual(await s.post(call(s.key, otp(), { attempt: 3 })), [503, "AUTH_UNAVAILABLE"]);
  assert.equal(s.lost().length, 1);
});

test("S4: the same event asked again gives Resend the same key and the same text", async () => {
  const s = open({ answers: [[500, {}], [200, { id: "m" }]] });
  assert.deepEqual(await s.post(call(s.key, otp())), [503, "MAIL_UNAVAILABLE"]);
  s.now += 7;
  assert.deepEqual(await s.post(call(s.key, otp(), { at: NOW + 7, attempt: 2 })), [200, null]);
  assert.deepEqual(s.sent[0], s.sent[1]);
  assert.match(s.sent[0].key, /550e8400-e29b-41d4-a716-446655440000/);
});

test("S5: Resend silent or failing is a 503; the last try, or one without time for another, is a loss", async () => {
  for (const answer of [[0], [500, {}], [503, {}]]) {
    const s = open({ answers: [answer] });
    for (const [attempt, late, lost] of [[1, 0, 0], [2, 5, 0], [3, 8, 1], [2, 11, 1]]) {
      s.now = NOW + late;
      assert.deepEqual(await s.post(call(s.key, otp(), { attempt, at: NOW + late })), [503, "MAIL_UNAVAILABLE"]);
      assert.equal(s.lost().length, lost, `${answer[0]}, try ${attempt}, ${late} s`);
    }
  }
});

test("S6: too many requests in the same second: one more try, and one only", async () => {
  const busy = [429, { name: "rate_limit_exceeded" }, { "retry-after": "0" }];
  const s = open({ answers: [busy, [200, { id: "m" }]] });
  assert.deepEqual(await s.post(call(s.key, otp())), [200, null]);
  const full = open({ answers: [busy] });
  assert.deepEqual(await full.post(call(full.key, otp())), [503, "MAIL_UNAVAILABLE"]);
  assert.equal(full.sent.length, 2);
  assert.deepEqual(full.lost(), []);
});

test("S7: the day's limit, or a refused key or domain, is a loss at once, and Neon does not insist", async () => {
  for (const [status, name] of [[429, "daily_quota_exceeded"], [429, "monthly_quota_exceeded"], [401, "validation_error"], [403, "validation_error"], [422, "invalid_from_address"]]) {
    const s = open({ answers: [[status, { name, message: `no more for ${TO}` }]] });
    assert.deepEqual(await s.post(call(s.key, otp())), [422, "MAIL_REFUSED"], name);
    assert.deepEqual(s.lost(), [{ sign_in_mail: "confirm", code: "lost", status, reason: name }]);
    assert.equal(s.sent.length, 1);
  }
});

test("S8: from 80 e-mails in the day, each one says so; below, or without the figure, nothing", async () => {
  for (const [used, expected] of [["79", 0], ["80", 1], ["100", 1], [undefined, 0], ["many", 0]]) {
    const s = open({ answers: [[200, { id: "m" }, used && { "x-resend-daily-quota": used }]] });
    assert.deepEqual(await s.post(call(s.key, otp())), [200, null]);
    assert.equal(s.logs.filter((line) => line.includes("mail_quota")).length, expected, String(used));
  }
});

test("S9: an address Resend refuses leaves a line and is not counted", async () => {
  const s = open({ answers: [[422, { name: "validation_error", message: `Invalid ${TO}` }]] });
  assert.deepEqual(await s.post(call(s.key, otp())), [422, "MAIL_REFUSED"]);
  assert.deepEqual(s.lost(), []);
  assert.ok(s.logs.some((line) => JSON.parse(line).code === "refused"));
});

test("S10: the language is the one the site wrote last, English without one of the eight", async () => {
  for (const [agent, lang] of [...LANGUAGES.map((lang) => [`${AGENT} AgoneticLang/${lang}`, lang]), [AGENT, "en"], [`${AGENT} AgoneticLang/xx`, "en"], [`${AGENT} AgoneticLang/constructor`, "en"], [undefined, "en"], [`AgoneticLang/ru ${AGENT} AgoneticLang/it`, "it"]]) {
    const s = open();
    await s.post(call(s.key, otp("email-verification", { user_agent: agent })));
    assert.match(s.sent[0].html, new RegExp(`<html lang="${lang}">`), String(agent));
  }
});

test("each kind has its own words in the eight languages, for a code and for a link", async () => {
  assert.deepEqual(Object.keys(AUTH_MAILS), LANGUAGES);
  for (const lang of LANGUAGES) {
    const seen = new Set(), agent = { user_agent: `${AGENT} AgoneticLang/${lang}` };
    for (const type of ["email-verification", "forget-password", "sign-in"])
      for (const made of [otp(type, agent), link(type, agent)]) {
        const s = open();
        assert.deepEqual(await s.post(call(s.key, made)), [200, null], `${lang} ${type}`);
        const [mail] = s.sent;
        assert.doesNotMatch(mail.subject + mail.text + mail.html, /undefined|\bnull\b|\{\w+\}/, `${lang} ${type}`);
        seen.add(mail.text.split("\n\n", 2).join(" "));
      }
    assert.equal(seen.size, 6, lang);
  }
});

test("a link goes whole in the text and escaped in the page, an hour is said as an hour, and the only other link is the contact", async () => {
  const s = open();
  await s.post(call(s.key, link()));
  const [mail] = s.sent;
  assert.ok(mail.text.includes(LINK));
  assert.deepEqual([...mail.html.matchAll(/href="([^"]+)"/g)].map(([, url]) => url), [LINK.replace("&", "&amp;"), "mailto:hello@app.example"]);
  assert.match(mail.text, /1 Stunde/);
  assert.doesNotMatch(mail.subject, /tok-secret/);
});

test("S11: a new kind of code leaves; a text message or another event does not, and says so", async () => {
  const s = open();
  assert.deepEqual(await s.post(call(s.key, otp("change-email"))), [200, null]);
  assert.equal(s.sent.length, 1);
  for (const made of [otp("phone-number", { delivery_preference: "sms" }, { phone_number: "+33600000000" }), { ...otp(), event_type: "user.created" }]) {
    assert.deepEqual(await s.post(call(s.key, made)), [200, null]);
    assert.equal(JSON.parse(s.logs.at(-1)).reason, "ignored");
  }
  assert.equal(s.sent.length, 1);
});

test("S11, S15: a call that asks for no e-mail is ignored even when the sender is off", async () => {
  const s = open({ env: { VEGA_RESEND_API_KEY: "", VEGA_MAIL_FROM: "" } });
  for (const made of [otp("phone-number", { delivery_preference: "sms" }), { ...otp(), event_type: "user.created" }]) {
    assert.deepEqual(await s.post(call(s.key, made)), [200, null]);
    assert.equal(JSON.parse(s.logs.at(-1)).reason, "ignored");
    assert.deepEqual(s.lost(), []);
  }
  assert.deepEqual(await s.post(call(s.key, otp())), [503, "MAIL_UNAVAILABLE"]);
  assert.equal(s.lost().length, 1);
  assert.equal(s.sent.length, 0);
});

test("S12: a signed event that cannot make an e-mail is a loss", async () => {
  const s = open();
  const broken = [
    otp("sign-in", {}, {}), otp("sign-in", {}, { email: "a@b.example, c@d.example" }), otp("sign-in", { otp_code: "" }), otp("sign-in", { otp_code: "<b>1</b>" }), { ...otp(), event_data: undefined },
    { ...otp(), event_id: undefined }, link("sign-in", { link_url: "http://app.example/x" }), link("sign-in", { link_url: "javascript:alert(1)" }), link("sign-in", { link_url: undefined }), null, [],
  ];
  for (const made of broken) {
    assert.deepEqual(await s.post(call(s.key, made)), [422, "MAIL_REFUSED"], JSON.stringify(made));
    assert.equal(s.lost().length, 1, JSON.stringify(made));
  }
  assert.deepEqual(await s.post(call(s.key, otp(), { body: "{" })), [422, "MAIL_REFUSED"]);
  assert.equal(s.sent.length, 0);
});

test("an event without a readable end says nothing of its length", async () => {
  for (const expires_at of [undefined, "soon", iso(NOW - 5)]) {
    const s = open();
    assert.deepEqual(await s.post(call(s.key, otp("sign-in", { expires_at }))), [200, null]);
    assert.doesNotMatch(s.sent[0].text, /minute|NaN/);
  }
});

test("S13: no line holds the code, the link, the address or Resend's words", async () => {
  for (const answers of [[[200, { id: "m" }, { "x-resend-daily-quota": "90" }]], [[422, { name: `x ${TO}`, message: TO }]], [[500, {}]]]) {
    const s = open({ answers }), lines = [];
    for (const made of [otp(), link(), otp("sign-in", { otp_code: "" })]) {
      await s.post(call(s.key, made, { attempt: 3 }));
      lines.push(...s.logs);
    }
    assert.ok(lines.length >= 3);
    assert.doesNotMatch(lines.join("\n"), new RegExp(`${CODE}|tok-secret|person@|example\\.com|192\\.0\\.2`));
  }
});

test("S14, S15: the codes need Resend's settings alone; without them each call is a loss and the account goes on", async () => {
  const wrong = open({ env: { VEGA_STRIPE_SECRET_KEY: "nope", VEGA_STRIPE_WEBHOOK_SECRET: "nope" } });
  assert.deepEqual(await wrong.post(call(wrong.key, otp())), [200, null]);
  for (const env of [{ VEGA_RESEND_API_KEY: "", VEGA_MAIL_FROM: "" }, { VEGA_MAIL_FROM: "" }, { VEGA_MAIL_FROM: "nobody" }]) {
    const s = open({ env });
    assert.deepEqual(await s.post(call(s.key, otp())), [503, "MAIL_UNAVAILABLE"]);
    assert.equal(s.lost().length, 1);
    assert.deepEqual(await s.post(event("POST", "/account/session")), [401, "SESSION_REQUIRED"]);
  }
});
