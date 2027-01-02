const SPARQL = "https://query.wikidata.org/sparql";
const COMMONS = "https://commons.wikimedia.org/w/api.php";

const WIKIDATA = "https://www.wikidata.org/w/api.php";

export function wikimediaRequest(fetcher, params, timeout, api = WIKIDATA) {
  const url = new URL(api);
  for (const [key, value] of Object.entries(params))
    url.searchParams.set(key, value);
  return fetcher(url.href, {
    headers: {
      ...(api === SPARQL && { Accept: "application/sparql-results+json" }),
      "User-Agent":
        "StatArena/1.0 (https://github.com/OrionQuantPlatform/STATARENA)",
    },
    signal: AbortSignal.timeout(timeout),
  });
}

export function wikidataClaims(fetcher, ids, timeout) {
  return wikimediaRequest(
    fetcher,
    { action: "wbgetentities", ids, props: "claims", format: "json" },
    timeout,
  );
}

// An unlabelled identity still competes for the current post or stadium.
function currentStatement(bindings, idKey, startKey) {
  const found = new Map();
  for (const row of bindings) {
    const id = row[idKey]?.value;
    if (!id) continue;
    const name = row[idKey + "Label"]?.value?.trim();
    const start = row[startKey]?.value || "";
    const item = found.get(id) || { id, start };
    if (start > item.start) item.start = start;
    if (name && !/^Q\d+$/.test(name)) item.name ||= name;
    item.image ||= row.image?.value;
    found.set(id, item);
  }
  const items = [...found.values()];
  if (items.length > 1) {
    if (items.some((item) => !item.start)) return null;
    items.sort((a, b) => b.start.localeCompare(a.start));
    if (items[0].start === items[1].start) return null;
  }
  return items[0]?.name ? items[0] : null;
}

const plainText = (value) =>
  String(value || "")
    .replace(/<[^>]*>/g, " ")
    .replace(/&amp;/g, "&")
    .replace(/&#39;|&apos;/g, "'")
    .replace(/&quot;/g, '"')
    .replace(/\s+/g, " ")
    .trim();

export async function commonsPhoto(filePath, fetcher = fetch) {
  if (!filePath) return null;
  let name;
  try {
    const url = new URL(filePath);
    if (url.hostname !== "commons.wikimedia.org") return null;
    const prefix = ["/wiki/Special:FilePath/", "/wiki/File:"].find((part) =>
      url.pathname.startsWith(part),
    );
    if (!prefix) return null;
    name = decodeURIComponent(url.pathname.slice(prefix.length));
  } catch {
    return null;
  }
  const response = await wikimediaRequest(
    fetcher,
    {
      action: "query",
      format: "json",
      prop: "imageinfo",
      iiprop: "url|extmetadata",
      iiurlwidth: "320",
      titles: `File:${name}`,
    },
    8000,
    COMMONS,
  );
  if (!response.ok) return null;
  const page = Object.values((await response.json()).query?.pages || {})[0];
  return commonsPhotoFromInfo(page?.imageinfo?.[0]);
}

export function commonsPhotoFromInfo(info) {
  const metadata = info?.extmetadata || {};
  // Commons may advertise its thumbnail host; its upload host serves the same
  // path and is already supported by the site's image ingestion pipeline.
  let imageUrl = info?.thumburl || info?.url;
  try {
    const image = new URL(imageUrl);
    if (image.hostname === "thumb.wikimedia.org")
      image.hostname = "upload.wikimedia.org";
    imageUrl = image.href;
  } catch {
    return null;
  }
  if (
    !/^https:\/\/upload\.wikimedia\.org\/wikipedia\/commons\//.test(
      imageUrl || "",
    ) ||
    !/^https:\/\/commons\.wikimedia\.org\//.test(info?.descriptionurl || "")
  )
    return null;
  return {
    url: imageUrl,
    sourceUrl: info.descriptionurl,
    author: plainText(metadata.Artist?.value),
    license: plainText(metadata.LicenseShortName?.value),
  };
}

/** Match through the published UEFA identity, never through a club name. */
export async function fetchWikidataClub(
  uefaId,
  { fetcher = fetch, now = () => new Date() } = {},
) {
  const ref = String(uefaId);
  if (!/^(?:\d{1,12}|Q[1-9]\d{0,11})$/.test(ref))
    throw new Error("Invalid club identity");
  const identityClause = ref.startsWith("Q")
    ? `VALUES ?club { wd:${ref} }`
    : `?club wdt:P7361 "${ref}".`;
  const query = `SELECT ?club ?stadium ?stadiumLabel ?stadiumAlias ?groundStart ?coach ?coachLabel ?coachStart ?image ?founded WHERE {
    ${identityClause}
    OPTIONAL {
      ?club p:P115 ?groundStatement. ?groundStatement ps:P115 ?stadium; wikibase:rank ?groundRank.
      FILTER(?groundRank != wikibase:DeprecatedRank)
      OPTIONAL { ?groundStatement pq:P580 ?groundStart. }
      OPTIONAL { ?stadium skos:altLabel ?stadiumAlias. FILTER(LANG(?stadiumAlias) = "fr") }
      FILTER(!BOUND(?groundStart) || ?groundStart <= NOW())
      FILTER NOT EXISTS { ?groundStatement pq:P582 ?groundEnd. FILTER(?groundEnd < NOW()) }
    }
    OPTIONAL {
      ?club p:P286 ?coachStatement. ?coachStatement ps:P286 ?coach; wikibase:rank ?coachRank.
      FILTER(?coachRank != wikibase:DeprecatedRank)
      OPTIONAL { ?coachStatement pq:P580 ?coachStart. }
      FILTER(!BOUND(?coachStart) || ?coachStart <= NOW())
      FILTER NOT EXISTS { ?coachStatement pq:P582 ?coachEnd. FILTER(?coachEnd < NOW()) }
      OPTIONAL { ?coach wdt:P18 ?image. }
    }
    OPTIONAL { ?club wdt:P571 ?founded. }
    SERVICE wikibase:label { bd:serviceParam wikibase:language "fr,en". }
  }`;
  const response = await wikimediaRequest(
    fetcher,
    { query, format: "json" },
    12000,
    SPARQL,
  );
  if (!response.ok) throw new Error(`Wikidata HTTP ${response.status}`);
  const rows = (await response.json()).results?.bindings || [];
  const clubs = [
    ...new Set(rows.map((row) => row.club?.value).filter(Boolean)),
  ];
  if (clubs.length !== 1) return null;
  const coach = currentStatement(rows, "coach", "coachStart");
  const stadium = currentStatement(rows, "stadium", "groundStart");
  let photo = null;
  try {
    photo = await commonsPhoto(coach?.image, fetcher);
  } catch {
    /* The name remains useful without a picture. */
  }
  const founded =
    rows
      .map((row) => row.founded?.value?.slice(0, 4))
      .filter((year) => /^\d{4}$/.test(year || ""))
      .sort()[0] || null;
  return {
    sourceUrl: clubs[0].replace(/^http:/, "https:"),
    fetchedAt: now().toISOString(),
    stadium: stadium?.name || null,
    stadiumId:
      stadium?.id?.match(
        /^https?:\/\/www\.wikidata\.org\/entity\/(Q[1-9]\d*)$/,
      )?.[1] || null,
    stadiumAlias:
      stadium?.id === "http://www.wikidata.org/entity/Q133566" &&
      rows.some((row) => row.stadiumAlias?.value === "San Siro")
        ? "San Siro"
        : null,
    coach: coach ? { sourceUrl: coach.id, name: coach.name, photo } : null,
    founded,
  };
}
