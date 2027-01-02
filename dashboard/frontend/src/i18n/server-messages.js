import { serverDictionary } from "./server-dictionary.js";
import frCoreMessages from "./messages-core/fr.js";
import frExtraMessages from "./messages-extra/fr.js";

export const loadServerCoreMessages = serverDictionary("core", frCoreMessages);
export const loadServerExtraMessages = serverDictionary(
  "extra",
  frExtraMessages,
);

export async function loadServerMessages(lang) {
  const [core, extra] = await Promise.all([
    loadServerCoreMessages(lang),
    loadServerExtraMessages(lang),
  ]);
  return { ...core, ...extra };
}
