import "../../assistant-styles.js";
// The plans as a country with an offer of its own sees them: /offres there, by proxy.js (src/services/visitor-offer.js).
import { notFound } from "next/navigation";
import PlansPage, {
  plansMetadata,
} from "../../../../../../src/views/PlansPage.jsx";
import {
  DEFAULT_LANGUAGE,
  normalizeLanguage,
} from "../../../../../../src/i18n/config.js";
import { paywallMode } from "../../../../../../src/services/plan-access.js";
import {
  OFFERS,
  hasOwnOffer,
} from "../../../../../../src/services/visitor-offer.js";

export const revalidate = 3600;

export const generateStaticParams = () =>
  Object.keys(OFFERS).map((country) => ({ country: country.toLowerCase() }));

const languageOf = async (params) =>
  normalizeLanguage((await params)?.lang) || DEFAULT_LANGUAGE;

export async function generateMetadata({ params }) {
  return paywallMode() ? plansMetadata(await languageOf(params)) : {};
}

export default async function Page({ params }) {
  const country = (await params).country.toUpperCase();
  if (!paywallMode() || !hasOwnOffer(country)) notFound();
  return <PlansPage lang={await languageOf(params)} country={country} />;
}
