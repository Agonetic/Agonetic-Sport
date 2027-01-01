import "../../assistant-styles.js";
// /dossiers/<its name>: a match dossier written by Agon, read by whoever has its link (proxy.js).
import { cache } from "react";
import { notFound } from "next/navigation";
import DossierPage, {
  dossierMetadata,
} from "../../../../../../src/views/DossierPage.jsx";
import {
  DEFAULT_LANGUAGE,
  normalizeLanguage,
} from "../../../../../../src/i18n/config.js";
import { readDossier } from "../../../../../../src/server/dossier.js";
import {
  assistantApiOrigin,
  assistantOn,
} from "../../../../../../src/services/account-switch.js";

const dossierOf = cache((id) =>
  readDossier(id, { origin: assistantApiOrigin() }),
);

export async function generateMetadata({ params }) {
  if (!assistantOn()) return {};
  const dossier = await dossierOf((await params).id);
  return dossier ? dossierMetadata(dossier) : {};
}

export default async function Page({ params }) {
  // The assistant off, as for a name nothing was kept under: the address does not exist.
  if (!assistantOn()) notFound();
  const { id, lang } = await params;
  const dossier = await dossierOf(id);
  if (!dossier) notFound();
  return (
    <DossierPage
      dossier={dossier}
      lang={normalizeLanguage(lang) || DEFAULT_LANGUAGE}
    />
  );
}
