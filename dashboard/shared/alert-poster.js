/**
 * The address of the picture in an alert's e-mail (/api/alert-image on the site): written by the account API, which sends
 * the e-mail, read by the site, which draws it. It says all that is drawn, so the picture of an e-mail never changes, and it
 * holds no name and no figure: nobody can have us say something of a player with an address of their own.
 */
const FILE = /^[a-f0-9]{64}\.(?:webp|png|jpe?g)$/;
/** The columns: ten matches, 0 to 100 each. */
export const COLUMNS = 10;

/** The file name of a portrait or a crest, which the API keeps under the hash of its bytes; null for another address. */
export function pictureFile(url) {
  if (typeof url !== "string") return null;
  const file = url.split("/").at(-1);
  return FILE.test(file) ? file : null;
}

/** `photo`, `crest`: file names or null; `bars`: ten numbers or null; `lit`: how many of the last are in the club's colour. Null when there is nothing to draw. */
export function posterPath({
  photo = null,
  crest = null,
  bars = null,
  lit = 0,
}) {
  if (!photo && !bars) return null;
  const params = new URLSearchParams();
  if (photo) params.set("photo", photo);
  if (crest) params.set("crest", crest);
  if (bars) {
    params.set(
      "bars",
      bars.map((bar) => Math.round(Math.min(100, Math.max(0, bar)))).join("-"),
    );
    params.set("lit", String(lit));
  }
  return `/api/alert-image?${params}`;
}

/** The rows of dots of the picture: with both, the columns alone, the player alone. */
export const POSTER_ROWS = { both: 88, bars: 64, photo: 72 };
export const posterKind = ({ photo, bars }) =>
  photo && bars ? "both" : bars ? "bars" : "photo";

/** The crest alone, as a PNG: some e-mail programs read no WebP. */
export const crestPath = (crest) =>
  `/api/alert-image?${new URLSearchParams({ crest })}`;

/** What an address asks for, or null when it is not one written above: one address a picture, so that the CDN keeps one copy. */
export function readPoster(url) {
  const photo = url.searchParams.get("photo"),
    crest = url.searchParams.get("crest"),
    written = url.searchParams.get("bars"),
    lit = Number(url.searchParams.get("lit"));
  if ([photo, crest].some((file) => file !== null && !FILE.test(file)))
    return null;
  const bars =
    written !== null && /^\d{1,3}(?:-\d{1,3}){9}$/.test(written)
      ? written.split("-").map(Number)
      : null;
  if (
    (written !== null && !bars) ||
    bars?.some((bar) => bar > 100) ||
    !Number.isInteger(lit) ||
    lit < 0 ||
    lit > COLUMNS
  )
    return null;
  const asked = { photo, crest, bars, lit };
  const path = posterPath(asked) ?? (crest ? crestPath(crest) : null);
  return path === url.pathname + url.search ? asked : null;
}
