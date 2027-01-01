import { createCardFontLoader } from "../../../../src/server/card-fonts.js";
import { ImageResponse } from "next/og";
import {
  reportQuery,
  sharedReport,
} from "../../../../src/server/report-data.js";
import {
  card,
  cardImages,
  HEIGHT,
  WIDTH,
} from "../../../../src/server/report-cards.jsx";
import {
  cardCacheHeaders,
  requestCardLanguage,
} from "../../../../src/i18n/cards-server.js";
import { fetchCardImageDataUrl } from "../../../../src/server/safe-card-image.js";
import { loadServerCoreMessages } from "../../../../src/i18n/server-messages.js";
import {
  reportStatus,
  reportImageUrl,
} from "../../../../src/services/reports.js";

export const dynamic = "force-dynamic";

const loadFonts = createCardFontLoader();

/** An image as a data URL, or nothing: a card never fails for a portrait or a crest. */
const dataUrl = (url) =>
  fetchCardImageDataUrl(url, { maxSide: 480, timeoutMs: 5000 });

/** GET /api/rapport/image?id=…&n=1…6[&season=…]&lang=…: one image of a report, 1080 × 1350 PNG. A query
 * the site does not write is refused before any read (400); an id or a season unknown answers 404, the same
 * for everyone a minute. */
export async function GET(request) {
  const query = reportQuery(new URL(request.url), "image");
  if (!query)
    return new Response("Image invalide.", {
      status: 400,
      headers: { "Cache-Control": "no-store" },
    });
  const { id, n, season, lang } = query;
  // An address without its language (an old link, one written by hand) leads to the same address naming the
  // visitor's (their cookie, else French): that one is kept by the CDN for everyone. Nothing is read or drawn here.
  if (!lang)
    return new Response(null, {
      status: 307,
      headers: {
        Location: reportImageUrl(id, n, season, requestCardLanguage(request)),
        "Cache-Control": "private, no-store",
        Vary: "Cookie",
      },
    });
  try {
    const report = await sharedReport(id, { season });
    if (!report)
      return new Response("Rapport indisponible.", {
        status: 404,
        headers: { "Cache-Control": "public, s-maxage=60" },
      });
    const urls = [...new Set(cardImages(report, n).filter(Boolean))];
    const status =
      report.match?.home.score == null && reportStatus(report.match?.status);
    const [loaded, fontData, messages] = await Promise.all([
      Promise.all(urls.map(dataUrl)),
      loadFonts(),
      status ? loadServerCoreMessages(lang) : null,
    ]);
    const images = Object.fromEntries(
      urls.map((url, i) => [url, loaded[i]]).filter(([, data]) => data),
    );
    return new ImageResponse(
      card(report, n, images, lang, messages?.[status]),
      {
        width: WIDTH,
        height: HEIGHT,
        fonts: fontData,
        headers: cardCacheHeaders(request),
      },
    );
  } catch (error) {
    console.error("report image failed", id, n, error?.message);
    return new Response("Image momentanément indisponible.", {
      status: 502,
      headers: { "Cache-Control": "no-store" },
    });
  }
}
