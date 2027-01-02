import { DEFAULT_LANGUAGE, normalizeLanguage } from "../i18n/config.js";
import { loadMessages, translate } from "../i18n/engine.js";

export async function homeMetadata(params) {
  const lang = normalizeLanguage((await params)?.lang) || DEFAULT_LANGUAGE;
  try {
    const messages = await loadMessages(lang);
    return {
      title: translate(messages, "nav.home", undefined, lang),
      alternates: { canonical: "/" },
    };
  } catch {
    return {
      title: "Vue d’ensemble",
      alternates: { canonical: "/" },
    };
  }
}
