import LegalPage, { legalMetadata } from "../views/LegalPage.jsx";
import { DEFAULT_LANGUAGE, normalizeLanguage } from "../i18n/config.js";

const language = async (params) =>
  normalizeLanguage((await params)?.lang) || DEFAULT_LANGUAGE;

/** Keep each notice and its canonical address tied to the same legal text. */
export function legalRoute(page) {
  return {
    async generateMetadata({ params }) {
      return legalMetadata(page, await language(params));
    },
    async Page({ params }) {
      const lang = await language(params);
      return <LegalPage page={page} lang={lang} />;
    },
  };
}
