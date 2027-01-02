// The page on which an account lets an application in (/autoriser), and the one that signs the person in first
// (/autoriser/connexion): the two pages Neon Auth's OAuth server asks for (backend/assistant/DEPLOYMENT.md), served only
// while the MCP server is on. A server component, outside the data providers as the assistant's.
import Authorize from "../components/Authorize.jsx";
import LegalShell from "../components/LegalShell.jsx";
import { DEFAULT_LANGUAGE } from "../i18n/config.js";
import { translate } from "../i18n/engine.js";
import { authorizeCopy } from "../i18n/plugins-server.js";
import { AUTHORIZE_PATH } from "../services/authorize.js";

export function authorizeMetadata(lang = DEFAULT_LANGUAGE) {
  const copy = authorizeCopy(lang);
  return {
    title: translate(copy, "title", { app: copy.app }, lang),
    robots: { index: false },
    referrer: "no-referrer",
  };
}

export default function AuthorizePage({ lang = DEFAULT_LANGUAGE, entering }) {
  return (
    <LegalShell path={AUTHORIZE_PATH} lang={lang}>
      <Authorize copy={authorizeCopy(lang)} entering={entering} />
    </LegalShell>
  );
}
