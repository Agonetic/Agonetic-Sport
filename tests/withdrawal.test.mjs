// The online withdrawal (docs/COMPTES_SITE.md section 15, L1 to L8): the statement is never lost, never forged into
// somebody else's cancellation, and always acknowledged.
import assert from "node:assert/strict";
import fs from "node:fs";
import { beforeEach, test } from "node:test";
import { SUPPORTED_LANGUAGES } from "../dashboard/frontend/src/i18n/config.js";
import { orderCopy, withdrawalCopy } from "../dashboard/frontend/src/i18n/subscription-server.js";
import { __resetWithdrawalsForTests, handleWithdrawal } from "../dashboard/frontend/src/server/withdrawal.js";
import { React, compile, renderToStaticMarkup } from "./support/render-component.mjs";
import { lateReads, openPage } from "./support/drive-component.mjs";

const ENV = { RESEND_API_KEY: "re_x", FEEDBACK_TO_EMAILS: "team@site.example", FEEDBACK_FROM_EMAIL: "Agonetic Sport <hello@site.example>" };
const STATEMENT = { name: "Jeanne d’Arc-Dupont", account: "jeanne@mail.example", receipt: "jeanne@mail.example", own: true, lang: "fr" };
const AT = Date.UTC(2026, 11, 24, 17, 5, 9);

/** Sends a statement. `api`: the account API's answer; `mail`: Resend's status, by recipient. */
async function send(body, { api, mail = () => 200, env = ENV, headers = {}, now = () => AT } = {}) {
  const mails = [], asked = [];
  const response = await handleWithdrawal(
    new Request("https://site.example/api/retractation", {
      method: "POST",
      headers: { "content-type": "application/json", "sec-fetch-site": "same-origin", cookie: "session=1", "x-forwarded-for": "192.0.2.1", ...headers },
      body: JSON.stringify(body),
    }),
    {
      env,
      now,
      fetch: async (_, { body: text }) => {
        const message = JSON.parse(text), status = mail(message.to[0]);
        if (status === 200) mails.push(message);
        return new Response("{}", { status });
      },
      account: {
        features: { auth: true, sync: true },
        upstream: "https://accounts.example",
        tokenCoalescer: null,
        getToken: async () => (api ? { token: "jwt" } : { error: "missing" }),
        fetch: async (url, { method }) => (asked.push(`${method} ${new URL(url).pathname}`), Response.json(api.body, { status: api.status ?? 200 })),
      },
    },
  );
  return { status: response.status, body: await response.json(), mails, asked };
}
const DONE = { body: { outcome: "done", refunded: 523, paid: 699, currency: "eur", email: STATEMENT.account } };
beforeEach(() => {
  __resetWithdrawalsForTests();
  console.error = () => {};
});

test("L1 signed in: stopped at once, the refund said, the receipt sent with its time, the team told", async () => {
  const { status, body, mails, asked } = await send(STATEMENT, { api: DONE });
  assert.equal(status, 200);
  assert.deepEqual(asked, ["POST /account/withdrawal"]);
  assert.match(body.next, /arrêté.*5,23\s€/);
  assert.match(body.received, /24 décembre 2026.*18:05:09.*jeanne@mail\.example/);
  const [team, receipt] = mails;
  assert.deepEqual([team.to, receipt.to], [["team@site.example"], ["jeanne@mail.example"]]);
  assert.equal(receipt.reply_to, "support@agonetic.com", "a customer replying to the receipt reaches subscription support");
  assert.equal(team.reply_to, STATEMENT.receipt, "the team's reply goes to the person who filed the request");
  assert.match(team.text, /Compte connecté : oui\n/);
  for (const body of [receipt.text, receipt.html])
    assert.match(body, /Je renonce à mon contrat[\s\S]*Jeanne d’Arc-Dupont[\s\S]*24 décembre 2026[\s\S]*5,23[\s\S]*merci de ne pas y répondre[\s\S]*support@agonetic\.com/);
});

test("L2 a typed address stops nothing: without the account's session, a person handles it", async () => {
  for (const [statement, api] of [[{ ...STATEMENT, own: false }, DONE], [STATEMENT, null]]) {
    const { status, body, mails, asked } = await send(statement, { api });
    assert.deepEqual([status, asked, body.next], [200, [], withdrawalCopy("fr").byHand]);
    assert.match(mails[0].subject, /à traiter à la main/);
    assert.match(mails[0].text, /Compte connecté : non vérifié/);
    assert.equal(mails.length, 2);
  }
  // Another address typed by hand in a signed-in browser: the team reads whose session it was.
  const { mails } = await send(STATEMENT, { api: { body: { ...DONE.body, email: "other@mail.example" } } });
  assert.match(mails[0].text, /Compte connecté : oui, mais avec l'adresse other@mail\.example/);
});

test("L3 the account API down or refusing: the statement still counts, handed to the team", async () => {
  for (const status of [500, 502, 503]) {
    const { body, mails } = await send(STATEMENT, { api: { status, body: { ok: false, error: { code: "PAYMENTS_FAILED" } } } });
    assert.equal(body.next, withdrawalCopy("fr").byHand);
    assert.equal(mails.length, 2);
    // It may have been stopped all the same: a second refund by hand would be one too many.
    assert.match(mails[0].text, /regarder d'abord dans Stripe/);
  }
});

test("L4 late, or nothing to stop: said as it is, never as done", async () => {
  for (const outcome of ["late", "none"]) {
    const { body, mails } = await send(STATEMENT, { api: { body: { outcome } } });
    assert.equal(body.next, withdrawalCopy("fr")[outcome]);
    assert.match(mails[0].text, new RegExp(`Résultat : ${outcome}`));
  }
});

test("L4b sent twice, or during the free days: what happened, not a refund that will not come", async () => {
  const copy = withdrawalCopy("fr");
  const again = await send(STATEMENT, { api: { body: { ...DONE.body, again: true } } });
  assert.match(again.body.next, /^Votre abonnement est déjà arrêté\. 5,23/);
  assert.match(again.mails[0].subject, /faite/);
  const trial = await send(STATEMENT, { api: { body: { ...DONE.body, refunded: 0, paid: 0 } } });
  assert.equal(trial.body.next, `${copy.done} ${copy.free}`);
  // Paid, and nothing left to give back.
  assert.equal((await send(STATEMENT, { api: { body: { ...DONE.body, refunded: 0 } } })).body.next, copy.done);
});

test("L5 neither done nor told to anyone is a failure to send again; done without a mail is still done", async () => {
  const manual = { ...STATEMENT, own: false };
  assert.equal((await send(manual, { env: {} })).body.error.code, "NOT_SENT");
  assert.equal((await send(manual, { mail: (to) => (to === "team@site.example" ? 500 : 200) })).status, 502);
  const done = await send(STATEMENT, { api: DONE, env: {} });
  const kept = /n’a pas pu partir.*24 décembre 2026.*18:05:09/;
  assert.equal(done.status, 200);
  assert.match(done.body.received, kept);
  const unacknowledged = await send(manual, { mail: (to) => (to === "team@site.example" ? 200 : 500) });
  assert.equal(unacknowledged.status, 200);
  assert.match(unacknowledged.body.received, kept);
});

test("L6 the form cannot be made to send a message: names only, plain addresses, this site only, a few times", async () => {
  for (const more of [{ name: "Visit https://evil.example" }, { name: "a".repeat(81) }, { name: "" }, { name: "Appelez le 06 12 34 56 78" }, { receipt: "a@b.example, c@d.example" }, { receipt: "x" }, { account: 'a"@b.example' }, { website: "x" }])
    assert.equal((await send({ ...STATEMENT, ...more }, { api: DONE })).status, 400, JSON.stringify(more));
  assert.equal((await send(STATEMENT, { headers: { "sec-fetch-site": "cross-site" } })).status, 403);
  // Each refused field is named, for the form to mark it.
  const refused = await send({ ...STATEMENT, name: "a@b", receipt: "x" }, { api: DONE });
  assert.deepEqual(refused.body.error, { code: "INVALID_REQUEST", fields: ["name", "receipt"] });
  // Real names, and no link out of one.
  for (const name of ["O", "J. Dupont", "Société 3D & Fils (Lyon)", "evil.example"]) {
    __resetWithdrawalsForTests();
    const { status, mails } = await send({ ...STATEMENT, name }, { api: DONE });
    assert.equal(status, 200, name);
    assert.doesNotMatch(mails[1].text, /evil\.example/);
  }
  __resetWithdrawalsForTests();
  const many = [];
  for (let i = 0; i < 6; i++) many.push((await send(STATEMENT, { api: DONE })).status);
  assert.deepEqual(many, [200, 200, 200, 200, 200, 429]);
  assert.equal((await send(STATEMENT, { api: DONE, headers: { "x-forwarded-for": "192.0.2.2" } })).status, 200);
  assert.equal((await send(STATEMENT, { api: DONE, now: () => AT + 600_000 })).status, 200);
});

test("L7 every language says the same things, with the same holes, and writes its own receipt", async () => {
  const holes = (text) => (String(text).match(/\{\w+\}/g) || []).sort().join();
  for (const copy of [orderCopy, withdrawalCopy])
    for (const lang of SUPPORTED_LANGUAGES) {
      assert.deepEqual(Object.keys(copy(lang)), Object.keys(copy("fr")), lang);
      for (const [key, text] of Object.entries(copy(lang))) {
        assert.ok(text.length, `${lang} ${key}`);
        assert.equal(holes(text), holes(copy("fr")[key]), `${lang} ${key}`);
      }
    }
  // The form is built from the sentence: its two blanks, each followed by its mark (components/WithdrawalForm.jsx).
  assert.equal(holes(withdrawalCopy("fr").letter), "{account},{name}");
  for (const lang of SUPPORTED_LANGUAGES) {
    __resetWithdrawalsForTests();
    const { mails } = await send({ ...STATEMENT, lang }, { api: DONE });
    assert.equal(mails[1].subject, withdrawalCopy(lang).mail[0]);
  }
});

test("L8 the terms' page keeps the marks by which the confirmation e-mail reads it (backend/account/src/mails.mjs)", () => {
  const view = fs.readFileSync(new URL("../dashboard/frontend/src/views/LegalPage.jsx", import.meta.url), "utf8");
  for (const mark of ['<article className="legal">', 'className="legal-facts"', 'className="legal-sibling"', '<span className="legal-heading">'])
    assert.ok(view.includes(mark), mark);
});

test("L11 « Confirm » tapped before the page's code is there: the browser sends the form nowhere, and what is typed stays", async (t) => {
  globalThis.React = React; // The component leaves it to the build.
  t.after(() => delete globalThis.React);
  const { default: WithdrawalForm } = await compile("components/WithdrawalForm.jsx", {
    react: React,
    "next/link": { __esModule: true, default: "a" },
    "../services/account-state.js": {},
  });
  const [form] = renderToStaticMarkup(React.createElement(WithdrawalForm, { copy: withdrawalCopy("fr") })).match(/<form[^>]*>/);
  // Without a method, the browser reads this page again with the name and the e-mails in its address.
  assert.match(form, / method="dialog"/);
  assert.doesNotMatch(form, / action=/);
});

test("An unresolved refund prompts the team to check the payment before confirming it", async () => {
  const { body, mails } = await send(STATEMENT, { api: { body: { outcome: "none", unresolved: true } } });
  assert.equal(body.next, withdrawalCopy("fr").byHand);
  assert.match(mails[0].text, /regarder d'abord dans Stripe/);
});

async function withdrawalForm(t, account, receipt = "") {
  const session = lateReads(), billing = lateReads();
  const { default: Form } = await compile("components/WithdrawalForm.jsx", {
    "next/link": { __esModule: true, default: "a" },
    "../services/account-state.js": { refreshSession: session.read, fetchAccountBilling: billing.read },
  });
  const copy = withdrawalCopy("fr");
  const view = await openPage(t).mount(Form, { copy });
  const form = (e) => e.type === "form";
  const field = (name, value) => ({ name, value, checkValidity() { return !!this.value; }, focus() {} });
  const elements = { name: field("name", ""), account: field("account", account), receipt: field("receipt", receipt) };
  view.find(form).props.ref.current = { elements };
  return { view, copy, session, billing, elements,
    submit: () => view.fire(form, "onSubmit"),
    edit: (target, value) => { target.value = value; return view.fire(form, "onInput", { target }); },
  };
}

for (const email of ["active@example.org", "active$&alias@example.org"])
  test("a delayed active session replaces the sign-in link on a prefilled withdrawal for " + email, async (t) => {
    const { view, copy, session, billing, elements } = await withdrawalForm(t, "different@example.org");
    const link = (e) => e.props.href === "/connexion?next=/retractation";
    assert.ok(view.has(link));
    await session.answer(0, { status: "signed-in", user: { email } });
    await billing.answer(0, { hasActiveSubscription: true });
    assert.equal(view.has(link), false);
    assert.equal(elements.account.value, "different@example.org");
    assert.equal(view.find((e) => e.props.role === "status").props.children[0], copy.other.split("{email}").join(email));
  });

test("the address actually submitted decides whether this is the signed-in account", async (t) => {
  const { session, billing, elements, submit } = await withdrawalForm(t, "");
  await session.answer(0, { status: "signed-in", user: { email: "active@example.org", name: "Jean" } });
  await billing.answer(0, { hasActiveSubscription: true });
  t.mock.method(globalThis, "FormData", function (form) {
    return Object.entries(form.elements).map(([name, field]) => [name, field.value]);
  });
  const sent = [];
  t.mock.method(globalThis, "fetch", async (_, init) => {
    sent.push(JSON.parse(init.body));
    return { json: async () => ({ ok: false }) };
  });
  // Browser autofill can replace a field without notifying React.
  for (const address of ["other@example.org", "ACTIVE@example.org"]) {
    elements.account.value = address;
    await submit();
  }
  assert.deepEqual(sent.map(({ account, own }) => [account, own]), [["other@example.org", false], ["ACTIVE@example.org", true]]);
});

test("after a refused withdrawal, only a suggested receipt follows the corrected account", async (t) => {
  const { view, session, elements, submit, edit } = await withdrawalForm(t, "first@example.org", "custom@example.org");
  await session.answer(0, { status: "signed-out" });
  await submit();
  assert.equal(view.find((e) => e.props.name === "name").props["aria-invalid"], true);
  await edit(elements.account, "next@example.org");
  assert.equal(elements.receipt.value, "custom@example.org");
  await edit(elements.receipt, "");
  await submit();
  assert.equal(elements.receipt.value, "next@example.org");
  await edit(elements.account, "corrected@example.org");
  assert.equal(elements.receipt.value, "corrected@example.org");
});

test("The address chosen for the receipt survives startup and later changes of the account address", async (t) => {
  const { Click, page } = await import("./support/early-page.mjs");
  const h = React.createElement;
  globalThis.React = React;
  t.after(() => delete globalThis.React);
  const { default: Form } = await compile("components/WithdrawalForm.jsx", {
    react: { ...React, useRef: (current) => ({ current }), useState: (value) => [value, () => {}], useEffect: () => {} },
    "next/link": { __esModule: true, default: "a" },
    "../services/account-state.js": {},
  });
  const chosen = "other@example.test", from = "first@example.test";
  const type = (input, value) => {
    input.shows = value;
    input.dispatchEvent(Object.assign(new Click("input"), { isTrusted: true }));
  };
  for (const order of ["account", "receipt then account", "account then receipt", "later"]) {
    const element = Form({ copy: withdrawalCopy("fr") });
    const p = page([]);
    p.window.location.pathname = "/retractation";
    const form = p.main.appendChild(p.tag("form", { method: element.props.method }));
    const props = (name) => ({ type: "email", "aria-label": name, name });
    const account = form.appendChild(p.field(props("account")));
    const receipt = form.appendChild(p.field(props("receipt")));
    receipt.dataset = {};
    element.props.ref.current = form;
    form.elements = { account, receipt };
    if (order.startsWith("receipt")) type(receipt, chosen);
    if (order !== "later") type(account, from);
    if (order.endsWith("receipt")) type(receipt, chosen);
    const react = await p.start(h("form", { method: element.props.method, onInput: element.props.onInput },
      h("input", props("account")), h("input", props("receipt"))));
    try {
      assert.deepEqual(react.errors, []);
      if (order === "later") { type(account, from); type(receipt, chosen); }
      p.pass(1000);
      assert.equal(account.value, from);
      assert.equal(receipt.value, order === "account" ? from : chosen, order);
      type(account, "next@example.test");
      assert.equal(receipt.value, order === "account" ? "next@example.test" : chosen, order);
      type(receipt, "");
      type(account, from);
      assert.equal(receipt.value, from);
    } finally {
      await react.end();
    }
  }
});

test("the address shown in the withdrawal receipt matches the actual delivery address", async () => {
  const receipt = "first$&last@example.org";
  const { status, body, mails } = await send({ ...STATEMENT, receipt }, { api: DONE });
  assert.equal(status, 200);
  assert.deepEqual(mails[1].to, [receipt]);
  assert.ok(body.received.includes(receipt), body.received);
});
