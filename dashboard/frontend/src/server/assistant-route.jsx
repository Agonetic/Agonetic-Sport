// The assistant's pages: /agon, the one that says it is closed in the visitor's country, and /agon/<a past conversation> (proxy.js). The server does not know which
// conversation, nor whose: the browser asks the account for it.
import { notFound } from "next/navigation";
import AssistantPage, {
  AssistantClosedPage,
  assistantMetadata,
} from "../views/AssistantPage.jsx";
import { DEFAULT_LANGUAGE, normalizeLanguage } from "../i18n/config.js";
import { assistantOn } from "../services/account-switch.js";

const languageOf = async (params) =>
  normalizeLanguage((await params)?.lang) || DEFAULT_LANGUAGE;

export const metadataOf = async ({ params }) =>
  assistantOn() ? assistantMetadata(await languageOf(params)) : {};

export async function pageOf({ params }, isPast = false) {
  // Off, the assistant is not announced: the address does not exist.
  if (!assistantOn()) notFound();
  return <AssistantPage lang={await languageOf(params)} isPast={isPast} />;
}

export async function closedPageOf({ params }) {
  if (!assistantOn()) notFound();
  return <AssistantClosedPage lang={await languageOf(params)} />;
}
