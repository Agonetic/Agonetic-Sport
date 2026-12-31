/**
 * The match dossiers Agon writes, as the site and the functions behind it both name them: the address of one, which is
 * its link, and the languages one is written in. Written by backend/assistant/src/dossier, drawn by
 * frontend/src/views/DossierPage.jsx.
 */
export const DOSSIERS_PATH = "/dossiers";
export const LANGUAGES = ["fr", "en", "es", "pt", "de", "nl", "it", "ru"];

const ID = "[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}";
const AT = new RegExp(`^${DOSSIERS_PATH}/(${ID})/?$`);

export const dossierPath = (id) => `${DOSSIERS_PATH}/${id}`;
/** The dossier at an address of the site, or null. */
export const dossierAt = (pathname) =>
  AT.exec(String(pathname ?? ""))?.[1] ?? null;
