// The language of the sign-in e-mails. Neon Auth makes the codes and the account API sends them (backend/account,
// auth-mails.mjs); Neon's call to it has no field for a language, but repeats the browser's name (User-Agent) of the
// request. So the site adds its own there, for the requests that send an e-mail alone.
import {
  LANG_COOKIE,
  browserLanguage,
  normalizeLanguage,
} from "../i18n/config.js";

const SENDS_MAIL =
  /\/(?:sign-up\/email|email-otp\/(?:send-verification-otp|request-password-reset)|forget-password\/email-otp|request-password-reset)\/?$/;
const MARK = /\s*\bAgoneticLang\/\S*/g;

function languageOf(headers) {
  const cookie = (headers.get("cookie") || "")
    .split(";")
    .map((part) => part.trim())
    .find((part) => part.startsWith(`${LANG_COOKIE}=`));
  return (
    normalizeLanguage(cookie?.slice(LANG_COOKIE.length + 1)) ||
    browserLanguage(headers.get("accept-language"))
  );
}

/** The request to give Neon: the same, with the site's language after the browser's name when it sends an e-mail. */
export function withMailLanguage(request) {
  if (
    request.method !== "POST" ||
    !SENDS_MAIL.test(new URL(request.url).pathname)
  )
    return request;
  const agent = (request.headers.get("user-agent") || "")
    .replace(MARK, "")
    .trim();
  const lang = languageOf(request.headers);
  const headers = new Headers(request.headers);
  headers.set(
    "user-agent",
    [agent, lang && `AgoneticLang/${lang}`].filter(Boolean).join(" "),
  );
  return new Request(request, { headers });
}
