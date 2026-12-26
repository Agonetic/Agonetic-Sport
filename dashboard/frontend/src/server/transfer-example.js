/**
 * What « S'il signe là » opens on, for the page's HTML: the site's example, his best club, and the tool's texts. The
 * browser asked for the texts, then the example, then the club, once all its code had started.
 */
import { DEFAULT_LANGUAGE, normalizeLanguage } from "../i18n/config.js";
import { readTextsJson } from "../i18n/details-server.js";
import { exampleAddress, named, signingKey } from "../services/transfer.js";
import { serverJson } from "./directory-bootstrap.js";
import { pageReads } from "./page-read.js";

// Each read; the page is made in advance, nobody waits for it.
const READ_MS = 2500;
// The figures are worked out once a day. Past this, the page shows its skeleton until the browser has read them.
const SHOWN_MS = 12 * 3600_000;
/** The texts change with the site alone: the browser does not ask for them again. */
const FOR_GOOD = Number.MAX_SAFE_INTEGER;

/** The page's bootstrap with them; as it is, without the season, the texts, or a player and his best club. */
export async function withTransferExample(
  bootstrap,
  lang,
  { fetchJson = serverJson, now = Date.now(), texts = readTextsJson } = {},
) {
  if (!bootstrap?.resources?.manifest) return bootstrap;
  const code = normalizeLanguage(lang) || DEFAULT_LANGUAGE;
  const { read, madeAt } = pageReads(fetchJson, now);
  const ask = async (club) =>
    named(
      await read(`/api/forecasts/${exampleAddress(club)}`, {
        signal: AbortSignal.timeout(READ_MS),
      }),
    );
  try {
    const [pack, example] = await Promise.all([texts("tools", code), ask("")]);
    const { best, clubs, player } = example;
    if (!pack || !player || !clubs.some(({ id }) => id === best))
      return bootstrap;
    const there = await ask(best).catch(() => null);
    const made = madeAt();
    if (now - made > SHOWN_MS) return bootstrap;
    const seeds = {
      [signingKey(exampleAddress(""))]: example,
      ...(there?.dots && { [signingKey(exampleAddress(best))]: there }),
    };
    const each = (value) =>
      Object.fromEntries(Object.keys(seeds).map((key) => [key, value]));
    return {
      ...bootstrap,
      resources: {
        ...bootstrap.resources,
        ...seeds,
        [`tool-texts:${code}`]: pack,
      },
      resourceTimes: {
        ...bootstrap.resourceTimes,
        ...each(made),
        [`tool-texts:${code}`]: FOR_GOOD,
      },
      resourceUntil: { ...bootstrap.resourceUntil, ...each(made + SHOWN_MS) },
    };
  } catch {
    return bootstrap;
  }
}
