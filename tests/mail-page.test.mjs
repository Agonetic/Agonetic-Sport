// The page of every e-mail a visitor gets (dashboard/shared/mail-page.js): FAILURE_MODES.md of backend/account, section 16.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { SUPPORTED_LANGUAGES } from "../dashboard/frontend/src/i18n/config.js";
import { MAIL_FOOT, MAIL_MARK, button, codeLine, footLines, links, mailPage, paragraph, rows } from "../dashboard/shared/mail-page.js";

const SITE = "https://site.example", CONTACT = "help@site.example";
const made = (more = {}) => mailPage({ lang: "fr", subject: "Sujet", title: "Titre", inner: paragraph("Bonjour"), site: SITE, contact: CONTACT, ...more });

test("E1 every language of the site says not to reply and where to write", () => {
  assert.deepEqual(Object.keys(MAIL_FOOT).sort(), [...SUPPORTED_LANGUAGES].sort());
  for (const lang of SUPPORTED_LANGUAGES) {
    const [noReply, question] = footLines(lang, CONTACT), html = made({ lang });
    assert.ok(question.includes(CONTACT) && !/[{}]/.test(noReply + question), lang);
    assert.ok(html.includes(noReply) && html.includes(`href="mailto:${CONTACT}"`), lang);
  }
});

test("E2 the symbol is a square PNG of the site, four times its drawn size, and the name next to it is text", () => {
  const file = readFileSync(new URL(`../dashboard/frontend/public${MAIL_MARK}`, import.meta.url));
  assert.deepEqual([file.toString("latin1", 1, 4), file.readUInt32BE(16), file.readUInt32BE(20)], ["PNG", 160, 160]);
  assert.ok(file.length < 10_000, `${file.length} bytes`);
  assert.match(made(), new RegExp(`<img src="${SITE}${MAIL_MARK}" alt="" width="40" height="40"[^>]*></td><td class="ink"[^>]*>Agonetic</td>`));
});

test("E3 what somebody typed is text, never a tag or a link", () => {
  const bad = '"><img src=x onerror=1>&';
  for (const html of [paragraph(bad), codeLine(bad), rows([[bad, bad]]), button(bad, bad), links([[bad, bad]]), made({ title: bad, subject: bad, contact: bad })]) {
    assert.ok(!html.includes("<img src=x"), html);
    assert.ok(html.includes("&lt;img src=x onerror=1&gt;&amp;"));
  }
  // An address with « $& » in it is not a pattern.
  assert.ok(made({ contact: "a$&b@site.example" }).includes("mailto:a$&amp;b@site.example"));
});

test("E4 French signs stay with their word", () => {
  assert.match(paragraph("Depuis « Mon compte ». Une question ?"), /«\u00a0Mon compte\u00a0»\. Une question\u00a0\?/);
});

test("E7 no box and no rounded corner: the owner turned them down", () => {
  const all = made({ inner: codeLine("123456") + rows([["Plus", "6,99 €"]]) + button("Mon compte", SITE) + links([["CGV", SITE]]) });
  assert.doesNotMatch(all, /border-radius|box-shadow/);
});
