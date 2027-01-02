import {
  BRAND_NAME,
  BRAND_SHARE_IMAGE,
  ORGANIZATION_NAME,
} from "../brand-config.js";
import { LANGUAGE_META } from "../i18n/config.js";

/** Keep the page title unbranded. Only the social cards carry the site name. */
export function shareMetadata({
  title,
  description,
  canonical,
  code,
  image = BRAND_SHARE_IMAGE,
  alt = ORGANIZATION_NAME,
  url = canonical,
  separator = " — ",
  directory = false,
}) {
  const locale = LANGUAGE_META[code]?.ogLocale || "fr_FR";
  const card = { title: title + separator + BRAND_NAME, description };
  return {
    title,
    description,
    alternates: { canonical },
    openGraph: {
      ...(directory
        ? { ...card, locale }
        : { type: "website", locale, siteName: BRAND_NAME, ...card }),
      url,
      images: [{ url: image, width: 1200, height: 630, alt }],
    },
    twitter: { card: "summary_large_image", ...card, images: [image] },
  };
}
