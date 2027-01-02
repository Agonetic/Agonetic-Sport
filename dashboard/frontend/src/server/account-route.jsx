import { notFound } from "next/navigation";
import { accountFeatures } from "../services/account-switch.js";
import { localizedPageMetadata } from "../i18n/server.js";
import { DEFAULT_LANGUAGE, normalizeLanguage } from "../i18n/config.js";
import { loadServerExtraMessages } from "../i18n/server-messages.js";
import { I18nExtraSeed } from "../i18n/extra-client.js";

export async function accountMetadata(params, key, canonical, fallback) {
  const meta = await localizedPageMetadata(
    key,
    canonical,
    fallback,
    (await params)?.lang,
  );
  return { ...meta, robots: { index: false } };
}

export async function renderAccountPage(View, params) {
  if (!accountFeatures().auth) notFound();
  const lang = normalizeLanguage((await params)?.lang) || DEFAULT_LANGUAGE;
  const extra =
    lang === DEFAULT_LANGUAGE ? null : await loadServerExtraMessages(lang);
  return (
    <>
      {extra && <I18nExtraSeed lang={lang} messages={extra} />}
      <View />
    </>
  );
}
