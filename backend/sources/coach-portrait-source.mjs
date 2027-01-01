import { commonsPhotoFromInfo } from "../../dashboard/frontend/src/services/wikidata-club.js";

const headers = {
  "User-Agent": "Agonetic/1.0 (https://github.com/Agonetic/Agonetic-Sport)",
};

/** Resolve many exact names together to avoid one search request per coach. */
export async function findCoachPortraitBatch(names, fetcher = fetch) {
  const requested = [
    ...new Set(
      names.filter(
        (name) =>
          typeof name === "string" &&
          name.trim().length >= 3 &&
          name.length <= 100,
      ),
    ),
  ];
  const result = new Map(requested.map((name) => [name, null]));
  if (!requested.length) return result;
  const labels = requested
    .flatMap((name) => [
      `${JSON.stringify(name)}@en`,
      `${JSON.stringify(name)}@fr`,
    ])
    .join(" ");
  const query = `SELECT ?label ?person ?image WHERE { VALUES ?label { ${labels} } { ?person rdfs:label ?label } UNION { ?person skos:altLabel ?label } ?person wdt:P106 wd:Q628099. OPTIONAL { ?person wdt:P18 ?image. } }`;
  const response = await fetcher("https://query.wikidata.org/sparql", {
    method: "POST",
    headers: {
      ...headers,
      "Content-Type": "application/x-www-form-urlencoded",
      Accept: "application/sparql-results+json",
    },
    body: new URLSearchParams({ query, format: "json" }),
    signal: AbortSignal.timeout(30000),
  });
  if (!response.ok) throw new Error(`Portrait source HTTP ${response.status}`);
  const data = await response.json();
  if (data?.error || data?.errors || !Array.isArray(data?.results?.bindings))
    throw new Error("Invalid portrait source response");
  const entities = new Map();
  for (const row of data.results.bindings) {
    // VALUES binds the exact string from the request, even for an alternative label.
    const name = row?.label?.value,
      id = row?.person?.value;
    if (typeof name !== "string" || typeof id !== "string")
      throw new Error("Invalid portrait source binding");
    if (
      !result.has(name) ||
      !/^https?:\/\/www\.wikidata\.org\/entity\/Q[1-9]\d*$/.test(id)
    )
      continue;
    if (!entities.has(name)) entities.set(name, new Map());
    const persons = entities.get(name);
    if (!persons.get(id)) persons.set(id, row.image?.value);
  }
  const files = new Map();
  for (const [name, people] of entities) {
    if (people.size !== 1) continue;
    const path = people.values().next().value;
    if (!path) continue;
    try {
      const url = new URL(path),
        prefix = "/wiki/Special:FilePath/";
      if (
        url.hostname !== "commons.wikimedia.org" ||
        !url.pathname.startsWith(prefix)
      )
        continue;
      files.set(
        name,
        "File:" + decodeURIComponent(url.pathname.slice(prefix.length)),
      );
    } catch {
      /* Skip malformed file references. */
    }
  }
  if (!files.size) return result;
  const params = new URLSearchParams({
    action: "query",
    format: "json",
    prop: "imageinfo",
    iiprop: "url|extmetadata",
    iiurlwidth: "320",
    titles: [...new Set(files.values())].join("|"),
  });
  const commons = await fetcher(
    `https://commons.wikimedia.org/w/api.php?${params}`,
    { headers, signal: AbortSignal.timeout(10000) },
  );
  if (!commons.ok)
    throw new Error(`Portrait image source HTTP ${commons.status}`);
  const images = await commons.json();
  const pages = images?.query?.pages;
  if (images?.error || images?.errors || !pages || typeof pages !== "object")
    throw new Error("Invalid portrait image source response");
  // Commons treats underscores as spaces and reports other title changes explicitly.
  const title = (file) => file.replaceAll("_", " ");
  const normalized = new Map(
    (images.query.normalized ?? []).map(({ from, to }) => [
      title(from),
      title(to),
    ]),
  );
  const photos = new Map();
  for (const page of Object.values(pages)) {
    if (typeof page?.title !== "string")
      throw new Error("Invalid portrait image source page");
    const absent =
      "missing" in page || "invalid" in page || page.imagerepository === "";
    const info = page.imageinfo?.[0];
    if (!absent && (!info?.descriptionurl || !(info.url || info.thumburl)))
      throw new Error("Incomplete portrait image source page");
    photos.set(title(page.title), absent ? null : commonsPhotoFromInfo(info));
  }
  for (const [name, file] of files) {
    const key = normalized.get(title(file)) ?? title(file);
    if (!photos.has(key))
      throw new Error("Incomplete portrait image source response");
    result.set(name, photos.get(key));
  }
  return result;
}
