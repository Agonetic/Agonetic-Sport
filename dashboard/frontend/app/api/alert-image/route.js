import {
  clubColour,
  drawPoster,
  facePixels,
} from "../../../src/server/alert-poster.js";
import { fetchCardImageBytes } from "../../../src/server/safe-card-image.js";
import { API_ORIGIN } from "../../../src/api-origin.js";
import { readPoster } from "../../../../shared/alert-poster.js";

export const dynamic = "force-dynamic";

const CREST_SIDE = 152;
const refuse = (status, cache) =>
  new Response(null, { status, headers: { "Cache-Control": cache } });
const pictureOf = (file) =>
  file &&
  fetchCardImageBytes(`${API_ORIGIN}/data/sources/v2/images/${file}`, {
    timeoutMs: 3000,
  });

/**
 * GET /api/alert-image?photo=…&crest=…&bars=…&lit=…: the picture of an alert's e-mail, or the crest alone (shared/
 * alert-poster.js writes the address). `X-Club-Colour` tells who sends the e-mail the colour drawn, for the figure under it.
 */
export async function GET(request) {
  const asked = readPoster(new URL(request.url));
  if (!asked) return refuse(400, "public, max-age=3600");
  try {
    const [photo, crest] = await Promise.all(
      [asked.photo, asked.crest].map(pictureOf),
    );
    // Not kept: a photo that did not come today must not be missing for good.
    if ((asked.photo && !photo) || (asked.crest && !crest))
      return refuse(502, "no-store");
    const sharp = (await import("sharp")).default;
    const headers = {
      "Content-Type": "image/png",
      "Cache-Control": "public, max-age=31536000, s-maxage=31536000, immutable",
      "X-Content-Type-Options": "nosniff",
    };
    if (!asked.photo && !asked.bars)
      return new Response(
        await sharp(crest)
          .resize(CREST_SIDE, CREST_SIDE, {
            fit: "contain",
            background: "#0000",
          })
          .png()
          .toBuffer(),
        { headers },
      );
    const colour = crest
      ? clubColour(
          await sharp(crest)
            .resize(96, 96, { fit: "inside" })
            .ensureAlpha()
            .raw()
            .toBuffer(),
        )
      : null;
    const { data, width, height } = drawPoster({
      ...asked,
      face: photo && (await facePixels(sharp(photo))),
      colour,
    });
    const png = await sharp(data, { raw: { width, height, channels: 3 } })
      .png({ palette: true, colours: 160, dither: 0 })
      .toBuffer();
    return new Response(png, {
      headers: { ...headers, ...(colour && { "X-Club-Colour": colour }) },
    });
  } catch (error) {
    console.error("alert image failed", error?.message);
    return refuse(502, "no-store");
  }
}
