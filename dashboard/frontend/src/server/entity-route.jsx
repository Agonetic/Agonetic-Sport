import { cache } from "react";
import Providers from "../../app/providers.jsx";
import DetailsSeed from "../components/DetailsSeed.jsx";
import { clubFirstReader } from "./club-first.js";
import { prepareEntityBootstrap, resolveEntityId } from "./entity-bootstrap.js";
import {
  matchPageAhead,
  matchPageScript,
  matchReadsAhead,
  readsAheadScript,
} from "./match-reads-ahead.js";
import { playerFirstReader } from "./player-first.js";
import { entityJsonLd, entityMetadata, safeJsonLd } from "./seo.js";
import { loadServerDetails } from "../i18n/details-server.js";
import { DEFAULT_LANGUAGE, normalizeLanguage } from "../i18n/config.js";

const first = (value) => (Array.isArray(value) ? value[0] : value) || "";

function splitEntitySegment(segment) {
  const [rawId = "", rawSeason = ""] = decodeURIComponent(segment || "").split(
    "~",
  );
  const season = /^\d{4}-\d{4}$/.test(rawSeason)
    ? rawSeason.replace("-", "/")
    : "";
  return { rawId, season };
}

/** `lang`: a static page's, made once for each; "" for a page made for each visitor. */
const loadEntityBootstrap = cache(async (kind, id, season, v, lang) => {
  const params = new URLSearchParams();
  if (id) params.set("id", id);
  if (season) params.set("season", season);
  if (v) params.set("v", v);
  return prepareEntityBootstrap(kind, params, undefined, undefined, {
    // VEGA_CLUB_FIRST=off in the site's settings: a club's page is made without its first view, as it was before.
    // VEGA_PLAYER_FIRST=off: the same for a player's.
    ...(process.env.VEGA_CLUB_FIRST !== "off" && { clubFirstReader }),
    ...(process.env.VEGA_PLAYER_FIRST !== "off" && { playerFirstReader }),
    // VEGA_LIVE_VIEW=off: a match in play is shown once its page's code has read it.
    liveView: process.env.VEGA_LIVE_VIEW !== "off",
    page: lang && `${kind}:${lang}:${id}:${season}`,
  });
});

export async function buildDirectoryMetadata(kind, params) {
  const lang = normalizeLanguage((await params)?.lang) || DEFAULT_LANGUAGE;
  return entityMetadata(kind, null, null, lang);
}

export async function buildStaticEntityMetadata(kind, params) {
  const resolved = await params;
  const lang = normalizeLanguage(resolved?.lang) || DEFAULT_LANGUAGE;
  const { rawId, season } = splitEntitySegment(resolved?.id);
  const id = resolveEntityId(kind, rawId);
  const bootstrap = id
    ? await loadEntityBootstrap(kind, id, season, "", lang)
    : null;
  return entityMetadata(kind, id, bootstrap?.entityReady || null, lang);
}

// A rewind resolves the match in the browser so that neither the HTML
// nor its structured data disclose the score.
export const rewindsMatch = (values) => first(values?.rewind) === "1";

function dynamicQuery(values, rewind = false) {
  return {
    id: rewind ? "" : first(values?.id),
    season: first(values?.season),
    v: first(values?.v),
  };
}

export async function buildDynamicEntityMetadata(kind, params, searchParams) {
  const [resolved, values] = await Promise.all([params, searchParams]);
  const lang = normalizeLanguage(resolved?.lang) || DEFAULT_LANGUAGE;
  const query = dynamicQuery(values);
  const id = resolveEntityId(kind, query.id);
  const bootstrap = id
    ? await loadEntityBootstrap(kind, id, query.season, query.v, "")
    : null;
  return entityMetadata(kind, id, bootstrap?.entityReady || null, lang);
}

export async function renderDynamicEntityRoute(
  kind,
  Page,
  params,
  searchParams,
) {
  const [resolved, values] = await Promise.all([params, searchParams]);
  return renderEntityRoute(kind, Page, {
    lang: resolved?.lang,
    ...dynamicQuery(values, kind === "match" && rewindsMatch(values)),
  });
}

export async function renderEntityRoute(
  kind,
  Page,
  { lang, id, season = "", v = "", isStatic = false },
) {
  const safeLang = normalizeLanguage(lang) || DEFAULT_LANGUAGE;
  const parsed = splitEntitySegment(id);
  const safeId = resolveEntityId(kind, parsed.rawId);
  const safeSeason = season || parsed.season;
  const [bootstrap, details] = await Promise.all([
    safeId
      ? loadEntityBootstrap(
          kind,
          safeId,
          safeSeason,
          v,
          isStatic ? safeLang : "",
        )
      : null,
    safeLang !== "fr" ? loadServerDetails(safeLang) : null,
  ]);
  const ahead = v ? null : matchReadsAhead(bootstrap);
  const page = v ? null : matchPageAhead(bootstrap);
  const ld = entityJsonLd(
    kind,
    safeId,
    bootstrap?.entityReady || null,
    safeLang,
  );
  // Only the id and season belong to the cached route. A tab or date filter
  // from the request that regenerated the page must not be served to later visits.
  const staticQuery =
    isStatic && safeId
      ? new URLSearchParams({
          id: safeId,
          ...(safeSeason ? { season: safeSeason } : {}),
        }).toString()
      : "";
  const content = (
    <Providers
      scoped
      entity={Boolean(parsed.rawId)}
      bootstrap={bootstrap}
      renderedAt={isStatic ? (bootstrap?.now ?? Date.now()) : null}
      staticQuery={staticQuery}
    >
      <Page />
    </Providers>
  );
  return (
    <>
      {ahead && (
        <script dangerouslySetInnerHTML={{ __html: readsAheadScript(ahead) }} />
      )}
      {page && (
        <script dangerouslySetInnerHTML={{ __html: matchPageScript(page) }} />
      )}
      {ld && (
        <script
          type="application/ld+json"
          dangerouslySetInnerHTML={{ __html: safeJsonLd(ld) }}
        />
      )}
      {details ? (
        <DetailsSeed lang={safeLang} details={details}>
          {content}
        </DetailsSeed>
      ) : (
        content
      )}
    </>
  );
}
