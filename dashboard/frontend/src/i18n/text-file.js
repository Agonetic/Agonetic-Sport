/**
 * The address of a language's text file (public/i18n), with the version of the texts (next.config.mjs). Without it a
 * browser that kept an older copy shows the names of the texts added since (« scout.gap ») instead of the texts.
 */
export function textFile(folder, code) {
  const version = process.env.NEXT_PUBLIC_TEXTS_VERSION;
  return `/i18n/${folder}/${code}.json${version ? `?v=${version}` : ""}`;
}
