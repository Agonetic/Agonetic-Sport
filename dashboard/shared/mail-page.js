/**
 * The page of every e-mail a visitor gets from us: the codes and the subscription (backend/account), the receipt of a
 * withdrawal (the site). The logo, a title, what there is to say, and a foot that asks not to reply: straight lines and
 * white space, no box and no rounded corner (the owner's choice).
 * Tables and inline styles: Outlook and Gmail read little else. The <style> adds dark mode where it is read (Apple Mail).
 * The symbol is a picture with its own night behind it, so an app that turns the colours round leaves it whole; the name
 * next to it is text, and stays when pictures are refused.
 */

/** The first sentence says that nobody reads a reply, the second where to write. `{contact}`: an address. */
export const MAIL_FOOT = {
  fr: [
    "E-mail automatique, merci de ne pas y répondre.",
    "Une question ? Écrivez à {contact}.",
  ],
  en: [
    "This is an automatic email, please do not reply.",
    "Any question? Write to {contact}.",
  ],
  es: [
    "Correo automático, no respondas a este mensaje.",
    "¿Alguna pregunta? Escribe a {contact}.",
  ],
  pt: [
    "E-mail automático, não responda a esta mensagem.",
    "Alguma dúvida? Escreva para {contact}.",
  ],
  de: [
    "Automatische E-Mail, bitte nicht antworten.",
    "Fragen? Schreib an {contact}.",
  ],
  nl: [
    "Automatische e-mail, beantwoord dit bericht niet.",
    "Vragen? Schrijf naar {contact}.",
  ],
  it: [
    "Email automatica, non rispondere a questo messaggio.",
    "Domande? Scrivi a {contact}.",
  ],
  ru: [
    "Это автоматическое письмо, отвечать на него не нужно.",
    "Есть вопросы? Напишите на {contact}.",
  ],
};

/** The symbol on its night square, 160 × 160. Its address stays for good: the e-mails already sent read it there. */
export const MAIL_MARK = "/branding/agonetic/email-mark.png";

const FONT = "'Helvetica Neue',Helvetica,Arial,sans-serif";
const INK = "#121517",
  SOFT = "#6b6e70",
  LINE = "#dcdcd8";

export const escapeHtml = (text) =>
  String(text).replace(
    /[&<>"]/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c],
  );

/** Text as HTML, where French signs never start a line alone. */
const prose = (text) =>
  escapeHtml(text)
    .replace(/« /g, "«\u00a0")
    .replace(/ (?=[»?!:;])/g, "\u00a0");

const table = (inner, more = "") =>
  `<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"${more}>${inner}</table>`;

/** A paragraph. `isSoft`: what matters less. */
export const paragraph = (text, isSoft = false) =>
  `<p class="${isSoft ? "soft" : "ink"}" style="margin:0 0 14px;font-size:${isSoft ? 13 : 15}px;line-height:1.6;color:${isSoft ? SOFT : INK}">${prose(text)}</p>`;

/** A code to copy, in large. One word: the space between its figures is drawn, never copied. */
export const codeLine = (code) =>
  `<p class="ink" style="margin:36px 0;font-size:44px;line-height:1;font-weight:500;letter-spacing:.14em;color:${INK}">${escapeHtml(code)}</p>`;

/** Rows between two thin lines: [[what, value]]. */
export const rows = (all) =>
  table(
    all
      .map(
        ([what, value]) =>
          `<tr><td class="soft line" valign="top" style="padding:14px 16px 14px 0;border-top:1px solid ${LINE};font-size:15px;line-height:1.5;color:${SOFT}">${escapeHtml(what)}</td>` +
          `<td class="ink line" valign="top" align="right" style="padding:14px 0;border-top:1px solid ${LINE};font-size:15px;line-height:1.5;color:${INK}">${escapeHtml(value)}</td></tr>`,
      )
      .join(""),
    ` class="rows line" style="margin:28px 0;border-bottom:1px solid ${LINE}"`,
  );

/** People or matches between thin lines, each a link, with a figure on the right: [{ name, url, about, value, below }].
 *  Wide apart and in large: they are what the e-mail is for (the owner found the first ones too tight). */
export const people = (all) =>
  table(
    all
      .map(({ name, url, about, value, below }) => {
        const small = (text) =>
          text
            ? `<div class="soft" style="padding-top:8px;font-size:15px;line-height:1.5;font-weight:400;color:${SOFT}">${escapeHtml(text)}</div>`
            : "";
        return (
          `<tr><td class="ink line" valign="top" style="padding:30px 24px 30px 0;border-top:1px solid ${LINE};font-size:19px;line-height:1.4;color:${INK}"><a class="ink" href="${escapeHtml(url)}" style="color:${INK};text-decoration:none;font-weight:500">${escapeHtml(name)}</a>${small(about)}</td>` +
          `<td class="ink line" valign="top" align="right" style="padding:30px 0;border-top:1px solid ${LINE};font-size:19px;line-height:1.4;font-weight:500;white-space:nowrap;color:${INK}">${escapeHtml(value ?? "")}${small(below)}</td></tr>`
        );
      })
      .join(""),
    ` class="rows line" style="margin:40px 0 32px;border-bottom:1px solid ${LINE}"`,
  );

/** What the figures of `people` mean, or why the e-mail came. */
export const note = (text) =>
  `<p class="soft" style="margin:0 0 24px;font-size:15px;line-height:1.7;text-wrap:pretty;color:${SOFT}">${prose(text)}</p>`;

/** The name of a part of the e-mail, where it has several. */
export const heading = (text) =>
  `<p class="ink" style="margin:64px 0 0;font-size:19px;line-height:1.4;font-weight:500;color:${INK}">${prose(text)}</p>`;

/** The one thing to do. */
export const button = (label, url) =>
  `<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="margin:28px 0"><tr><td class="button" bgcolor="${INK}" style="background:${INK};mso-padding-alt:14px 24px"><a href="${escapeHtml(url)}" style="display:inline-block;padding:14px 24px;font-size:15px;line-height:1.2;font-weight:500;color:#ffffff;text-decoration:none">${escapeHtml(label)}</a></td></tr></table>`;

/** Other places to go: [[label, url]]. */
export const links = (all) =>
  `<p style="margin:0 0 16px;font-size:14px;line-height:1.9">${all.map(([label, url]) => `<a class="ink" href="${escapeHtml(url)}" style="color:${INK};text-decoration:underline">${escapeHtml(label)}</a>`).join("<br>")}</p>`;

/** What is under a line. */
export const under = (inner) =>
  `<div class="line" style="margin:40px 0 0;padding:28px 0 0;border-top:1px solid ${LINE}">${inner}</div>`;

const DARK = `.page{background:#121517!important}.ink{color:#f2f1ed!important}.soft,.soft a{color:#a3a6a8!important}.line{border-color:#33373a!important}.button{background:#f2f1ed!important}.button a{color:#121517!important}`;

/** The two sentences of the foot, as text. */
export const footLines = (lang, contact) =>
  MAIL_FOOT[lang].map((line) => line.replace("{contact}", contact));

/** `inner`: HTML, made with the pieces above. `site`: the site's origin. `contact`: the address that people write to. */
export function mailPage({ lang, subject, title, inner, site, contact }) {
  const [noReply, question] = MAIL_FOOT[lang];
  const write = question.replace(
    "{contact}",
    () =>
      `<a href="mailto:${escapeHtml(contact)}" style="color:${SOFT}">${escapeHtml(contact)}</a>`,
  );
  const head = table(
    `<tr><td width="40" style="width:40px"><img src="${escapeHtml(site)}${MAIL_MARK}" alt="" width="40" height="40" style="display:block;border:0"></td>` +
      `<td class="ink" style="padding-left:12px;font-size:19px;line-height:1;font-weight:500;letter-spacing:-.02em;color:${INK}">Agonetic</td></tr>`,
  );
  const foot = `<div class="soft line" style="margin:48px 0 0;padding:20px 0 0;border-top:1px solid ${LINE};font-size:13px;line-height:1.6;color:${SOFT}">${escapeHtml(noReply)}<br>${write}</div>`;
  return `<!doctype html><html lang="${lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="light dark"><meta name="supported-color-schemes" content="light dark"><meta name="format-detection" content="telephone=no,date=no,address=no"><title>${escapeHtml(subject)}</title><style>@media (max-width:560px){.in{padding:32px 24px 40px!important}}@media (prefers-color-scheme:dark){${DARK}}</style></head><body class="page" style="margin:0;padding:0;background:#ffffff;-webkit-text-size-adjust:100%">${table(
    `<tr><td class="in" align="center" style="padding:56px 24px 64px;font-family:${FONT}"><!--[if mso]><table role="presentation" width="480" cellpadding="0" cellspacing="0" border="0"><tr><td><![endif]-->${table(
      `<tr><td>${head}<h1 class="ink" style="margin:48px 0 14px;font-size:26px;line-height:1.25;font-weight:500;letter-spacing:-.02em;text-wrap:balance;color:${INK}">${prose(title)}</h1>${inner}${foot}</td></tr>`,
      ` style="max-width:480px;margin:0 auto;text-align:left"`,
    )}<!--[if mso]></td></tr></table><![endif]--></td></tr>`,
    ` class="page" bgcolor="#ffffff" style="background:#ffffff"`,
  )}</body></html>`;
}
