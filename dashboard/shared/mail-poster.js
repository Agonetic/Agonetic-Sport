/**
 * The page of an alert's e-mail, chosen by the owner on 31 December 2026: a poster. The player's name in large, his picture in
 * the dots of our symbol behind his ten matches (/api/alert-image), the two figures, one line on what changed. On paper in
 * the night too: a dark skin cannot be read in dots on a dark ground. Without pictures it still says everything.
 * Tables and inline styles, as mail-page.js. The styles written on the elements are the phone's: a program that reads no
 * <style> shows those.
 */
import { MAIL_MARK, button, escapeHtml, footLines } from "./mail-page.js";

const FONT = "'Helvetica Neue',Helvetica,Arial,sans-serif";
const INK = "#121517",
  SOFT = "#5f6264",
  LINE = "#d6d5d0",
  PAPER = "#f2f1ed";
const SIDE = "padding-left:24px;padding-right:24px";

const table = (inner, more = "") =>
  `<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"${more}>${inner}</table>`;
/** Text as HTML, where French signs never start a line alone and a figure keeps its unit. */
const prose = (text) =>
  escapeHtml(text)
    .replace(/« /g, "«\u00a0")
    .replace(/ (?=[»?!:;%])/g, "\u00a0");
const row = (inner, style = "") =>
  `<tr><td class="side" style="${SIDE};${style}">${inner}</td></tr>`;

/** On two lines, first name then the rest; an initial stays with its name. */
export function nameLines(name) {
  const [first, ...rest] = name.trim().split(/\s+/);
  return rest.length && first.replace(/[.'’-]/g, "").length > 2
    ? [first, rest.join(" ")]
    : [name.trim()];
}
/** The longer the line, the smaller the letters: [on a phone, on a computer]. */
const SIZES = [
  [8, 56, 76],
  [11, 42, 62],
  [15, 34, 50],
  [Infinity, 28, 40],
];

/** One of the two figures under the picture: { value, text, colour, isPast }. */
const figure = ({ value, text, colour, isPast }) =>
  `<td width="50%" valign="top" style="width:50%;padding:0 12px 0 0;font-size:15px;line-height:1.5;color:${isPast ? SOFT : INK}"><div class="figure" style="font-size:40px;line-height:1.15;font-weight:${isPast ? 500 : 700};letter-spacing:-.03em;color:${isPast ? SOFT : (colour ?? INK)}">${escapeHtml(value)}</div><div style="padding-top:6px">${prose(text)}</div></td>`;

/**
 * `label`: the kind of e-mail, at the top right; `title`: the alert's; `picture`: { src, height } or null; `crest`: an address or
 * null; `figures`: one or two; `sentence`, `note`: texts or null; `action`: [label, url]; `more`: HTML after it, made with the
 * pieces of mail-page.js; `manage`: [label, url].
 */
export function posterPage({
  lang,
  subject,
  label,
  title,
  name,
  about,
  crest,
  picture,
  figures,
  sentence,
  note,
  action,
  more = "",
  why,
  manage,
  site,
  contact,
}) {
  const lines = nameLines(name);
  const longest = Math.max(...lines.map((line) => line.length));
  const [, phone, computer] = SIZES.find(([most]) => longest <= most);
  const [noReply, question] = footLines(lang, contact);
  const mail = `<a href="mailto:${escapeHtml(contact)}" style="color:${SOFT}">${escapeHtml(contact)}</a>`;
  const head = table(
    `<tr><td width="36" style="width:36px"><img src="${escapeHtml(site)}${MAIL_MARK}" alt="" width="36" height="36" style="display:block;border:0"></td>` +
      `<td style="padding-left:12px;font-size:18px;line-height:1;font-weight:500;letter-spacing:-.02em;color:${INK}">Agonetic</td>` +
      `<td align="right" style="font-size:14px;line-height:1;color:${SOFT}">${escapeHtml(label)}</td></tr>`,
  );
  const top = table(
    `<tr><td valign="bottom"><h1 class="name" style="margin:0;font-size:${phone}px;line-height:.98;font-weight:700;letter-spacing:-.045em;color:${INK}">${lines.map(escapeHtml).join("<br>")}</h1></td>` +
      (crest
        ? `<td class="crest" width="60" valign="bottom" align="right" style="width:60px;padding:0 0 4px 12px"><img src="${escapeHtml(crest)}" alt="" width="60" height="60" style="display:block;border:0;width:60px;height:60px"></td>`
        : "") +
      "</tr>",
  );
  const body =
    row(head, "padding-top:32px") +
    row(
      `<p style="margin:0 0 14px;font-size:17px;line-height:1.4;color:${SOFT}">${prose(title)}</p>${top}` +
        (about
          ? `<p style="margin:18px 0 0;font-size:17px;line-height:1.5;color:${SOFT}">${prose(about)}</p>`
          : ""),
      "padding-top:48px",
    ) +
    (picture
      ? `<tr><td style="padding-top:24px"><img src="${escapeHtml(picture.src)}" alt="" width="600" height="${picture.height}" style="display:block;border:0;width:100%;height:auto"></td></tr>`
      : "") +
    (figures.length
      ? row(
          table(`<tr>${figures.map(figure).join("")}</tr>`),
          `padding-top:${picture ? 22 : 44}px`,
        )
      : "") +
    row(
      (sentence
        ? `<p style="margin:0 0 20px;font-size:22px;line-height:1.45;letter-spacing:-.012em;text-wrap:pretty;color:${INK}">${prose(sentence)}</p>`
        : "") +
        (note
          ? `<p style="margin:0;font-size:15px;line-height:1.65;text-wrap:pretty;color:${SOFT}">${prose(note)}</p>`
          : "") +
        button(...action) +
        more,
      "padding-top:44px",
    ) +
    row(
      `<div style="border-top:1px solid ${LINE};padding-top:22px;font-size:13px;line-height:1.75;color:${SOFT}">${prose(why)} <a href="${escapeHtml(manage[1])}" style="color:${SOFT};white-space:nowrap">${escapeHtml(manage[0])}</a><br>${escapeHtml(noReply)}<br>${escapeHtml(question).replace(escapeHtml(contact), () => mail)}</div>`,
      "padding-top:36px;padding-bottom:56px",
    );
  const wide = `.side{padding-left:0!important;padding-right:0!important}.name{font-size:${computer}px!important}.figure{font-size:46px!important}.crest,.crest img{width:76px!important}.crest img{height:76px!important}`;
  return `<!doctype html><html lang="${lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="light only"><meta name="supported-color-schemes" content="light only"><meta name="format-detection" content="telephone=no,date=no,address=no"><title>${escapeHtml(subject)}</title><style>:root{color-scheme:light only}@media (min-width:648px){${wide}}</style></head><body style="margin:0;padding:0;background:${PAPER};-webkit-text-size-adjust:100%">${table(
    `<tr><td align="center" style="font-family:${FONT}"><!--[if mso]><table role="presentation" width="600" cellpadding="0" cellspacing="0" border="0"><tr><td><![endif]-->${table(body, ` style="max-width:600px;margin:0 auto;text-align:left"`)}<!--[if mso]></td></tr></table><![endif]--></td></tr>`,
    ` bgcolor="${PAPER}" style="background:${PAPER}"`,
  )}</body></html>`;
}
