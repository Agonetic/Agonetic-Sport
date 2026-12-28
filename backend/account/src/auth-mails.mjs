/**
 * The codes and links of Neon Auth, sent by us: address confirmation, forgotten password, reset link. Neon makes them and
 * calls `POST /account/auth-mail` (its webhook, events `send.otp` and `send.magic_link`); it then sends nothing itself, and
 * tells the person « sent » whatever we answer. So a loss is written in the log, where an alarm reads it
 * (infra/aws/account.yaml). Failure modes: FAILURE_MODES.md, section 15.
 */
import { AUTH_MAILS } from "./auth-texts.mjs";
import { MAILS } from "./billing-texts.mjs";
import { escape, LOCALES, page } from "./mails.mjs";
import { EMAIL } from "./session.mjs";

const KINDS = { "email-verification": "confirm", "forget-password": "reset" };
const CODE = /^[A-Za-z0-9-]{4,12}$/;
const EVENT_ID = /^[\w-]{1,128}$/;
/** Neon's last try, and the seconds after which it has no time for another (15 in all, 5 for one of ours). */
const LAST_TRY = 3;
const NO_TIME_LEFT = 10;
/** Resend's own names for a refusal: words only, so that no address gets into the log. */
const NAME = /^[a-z_]{1,64}$/;

/** The language the site adds to the browser's name (dashboard/frontend/src/server/auth-language.js), or English. */
function languageOf(agent) {
  const lang = [...String(agent ?? "").matchAll(/\bAgoneticLang\/([a-z]{2})\b/g)].at(-1)?.[1];
  return lang && Object.hasOwn(AUTH_MAILS, lang) ? lang : "en";
}

/** « 5 minutes », « 1 hour », or null. Counted from the event: every try must give Resend the same text. */
function durationOf(event, lang) {
  const minutes = Math.round((Date.parse(event.event_data.expires_at) - Date.parse(event.timestamp)) / 60_000);
  if (!(minutes >= 1)) return null;
  const [value, unit] = minutes % 60 === 0 ? [minutes / 60, "hour"] : [minutes, "minute"];
  return new Intl.NumberFormat(LOCALES[lang] ?? lang, { style: "unit", unit, unitDisplay: "long" }).format(value);
}

const isHttps = (url) => typeof url === "string" && URL.canParse(url) && new URL(url).protocol === "https:";

/** The e-mail an event asks for: { kind, to, key, mail }, « ignored » when it asks for none, null when it cannot be made. */
export function readAuthEvent(event, contact) {
  const data = event?.event_data, isCode = event?.event_type === "send.otp";
  if (!event || typeof event !== "object" || Array.isArray(event)) return null;
  if ((!isCode && event.event_type !== "send.magic_link") || data?.delivery_preference === "sms") return "ignored";
  const to = event.user?.email;
  if (!data || !EVENT_ID.test(event.event_id ?? "") || typeof to !== "string" || !EMAIL.test(to)) return null;
  if (isCode ? !CODE.test(data.otp_code ?? "") : !isHttps(data.link_url)) return null;
  const type = isCode ? data.otp_type : data.link_type;
  const kind = Object.hasOwn(KINDS, type ?? "") ? KINDS[type] : "other";
  const lang = languageOf(data.user_agent), copy = AUTH_MAILS[lang], time = durationOf(event, lang);
  const [first, subject, label] = isCode ? [copy.code[kind], copy.subject.replace("{code}", data.otp_code)] : copy.link[kind];
  const after = [
    [...(time ? [copy.lasts.replace("{time}", time)] : []), isCode ? copy.keepCode : copy.keepLink].join(" "),
    copy.ignore,
    MAILS[lang].contact.replace("{contact}", contact),
  ];
  const line = (text) => `<p>${escape(text)}</p>`;
  const middle = isCode
    ? `<p style="margin:24px 0;font-size:34px;line-height:1.2;font-weight:700;letter-spacing:.16em">${data.otp_code}</p>`
    : `<p style="margin:24px 0"><a href="${escape(data.link_url)}" style="display:inline-block;padding:12px 20px;border-radius:8px;background:#101820;color:#fff;text-decoration:none">${escape(label)}</a></p>`;
  return {
    kind,
    to,
    key: `vega-auth-${event.event_id}`,
    mail: {
      subject,
      text: [first, isCode ? data.otp_code : data.link_url, ...after].join("\n\n"),
      html: page(lang, subject, line(first) + middle + after.map(line).join("")),
    },
  };
}

/**
 * `answer({ raw, headers })`: the code of front.mjs for Neon's call, null when the e-mail left or none was asked for, and
 * the reason for the log. A 5xx asks Neon for another try. `mailer`: null when Resend is not set up.
 */
export function createAuthMails({ verifier, mailer, clock, log }) {
  const lose = (kind, reason, status) => log(JSON.stringify({ sign_in_mail: kind, code: "lost", status, reason }));

  return async function answer({ raw, headers }) {
    const signature = headers["neon-better-auth-signature"], kid = headers["neon-better-auth-signature-kid"], timestamp = headers["neon-better-auth-timestamp"];
    if (!signature || !kid || !timestamp) return { code: "SIGNATURE_INVALID", reason: "unsigned" };
    const attempt = Number(headers["neon-better-auth-delivery-attempt"]);
    const signed = await verifier.verifyDetached(raw, { signature, kid, timestamp });
    if (!signed.ok) {
      const isRetried = signed.reason === "unavailable";
      if (!isRetried || attempt >= LAST_TRY) lose("unknown", signed.reason);
      return { code: isRetried ? "AUTH_UNAVAILABLE" : "SIGNATURE_INVALID", reason: signed.reason };
    }
    let event = null;
    try {
      event = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(raw));
    } catch {}
    if (!mailer) {
      lose("unknown", "not_configured");
      return { code: "MAIL_UNAVAILABLE", reason: "not_configured" };
    }
    const asked = readAuthEvent(event, mailer.contact);
    if (asked === "ignored") return { code: null, reason: "ignored" };
    if (!asked) {
      lose("unknown", "payload");
      return { code: "MAIL_REFUSED", reason: "payload" };
    }
    const { ok, status, name } = await mailer.deliver(asked.to, asked.mail, asked.key);
    if (ok) return { code: null };
    const reason = NAME.test(name ?? "") ? name : status ? "refused" : "no_answer";
    // The address itself: nothing for us to repair.
    if (status === 422 && name !== "invalid_from_address") {
      log(JSON.stringify({ sign_in_mail: asked.kind, code: "refused", status, reason }));
      return { code: "MAIL_REFUSED", reason };
    }
    const isRetried = status === 0 || status === 409 || status >= 500 || (status === 429 && !/_quota_exceeded$/.test(name ?? ""));
    if (!isRetried || attempt >= LAST_TRY || clock() - Date.parse(event.timestamp) / 1000 >= NO_TIME_LEFT) lose(asked.kind, reason, status);
    return { code: isRetried ? "MAIL_UNAVAILABLE" : "MAIL_REFUSED", reason };
  };
}
