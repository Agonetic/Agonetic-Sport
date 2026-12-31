/**
 * Where the assistant is closed (dashboard/shared/assistant-plans.js, ASSISTANT_CLOSED). The country is Vercel's word on
 * the request, x-vercel-ip-country, which a visitor cannot write: proxy.js gives these visitors the page that says so,
 * and server/assistant-proxy.js refuses their question before anything is asked. For the server alone: no page imports it.
 * Tests: tests/assistant-country.test.mjs.
 */
import { ASSISTANT_CLOSED } from "../../../shared/assistant-plans.js";
import { OFFER_COOKIE } from "./visitor-offer.js";

export const isAssistantClosed = (country) =>
  ASSISTANT_CLOSED.includes((country || "").trim().toUpperCase());

/**
 * In the head of every page, before it is drawn: the pages are the same files for every country, so the links to the
 * assistant are in them and hidden there (navigation.css), from the cookie that proxy.js sets (visitor-offer.js).
 */
export const assistantClosedScript = `if(/(?:^|; )${OFFER_COOKIE.replace(".", "\\.")}=(?:${ASSISTANT_CLOSED.join("|")})(?:;|$)/.test(document.cookie))document.documentElement.dataset.agon="closed"`;
