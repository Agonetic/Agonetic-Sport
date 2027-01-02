import "../../assistant-styles.js";
import { notFound } from "next/navigation";
import AuthorizePage, {
  authorizeMetadata,
} from "../../../../../../src/views/AuthorizePage.jsx";
import {
  DEFAULT_LANGUAGE,
  normalizeLanguage,
} from "../../../../../../src/i18n/config.js";
import { mcpOn } from "../../../../../../src/services/account-switch.js";

const languageOf = async (params) =>
  normalizeLanguage((await params)?.lang) || DEFAULT_LANGUAGE;

export async function generateMetadata({ params }) {
  return mcpOn() ? authorizeMetadata(await languageOf(params)) : {};
}

export default async function Page({ params }) {
  // Off, the MCP server is not announced: the address does not exist.
  if (!mcpOn()) notFound();
  return <AuthorizePage lang={await languageOf(params)} entering />;
}
