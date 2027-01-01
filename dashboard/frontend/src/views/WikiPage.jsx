// The Wiki & Glossary page (/wiki): calm typographic opening directly into the
// searchable lexicon of Agonetic Sport ratings, expected metrics, stats and abbreviations.
// Server component: full HTML renders at byte 0; only the active language's entries cross to the client.
import "../wiki.css";
import LegalShell from "../components/LegalShell.jsx";
import WikiExplorer from "../components/WikiExplorer.jsx";
import {
  DEFAULT_LANGUAGE,
  localeOf,
  normalizeLanguage,
} from "../i18n/config.js";
import { buildWikiData, wikiCopy } from "../i18n/wiki-server.js";
import { BRAND_NAME, SITE_URL } from "../brand-config.js";
import { shareMetadata } from "../server/share-metadata.js";
import { safeJsonLd } from "../server/seo.js";

function interpolate(template, vars = {}) {
  return String(template || "").replace(/\{([a-zA-Z0-9_]+)\}/g, (_, key) =>
    vars[key] == null ? "" : String(vars[key]),
  );
}

/** Localized metadata for /wiki with canonical pointing to the public address. */
export function wikiMetadata(lang = DEFAULT_LANGUAGE) {
  const code = normalizeLanguage(lang) || DEFAULT_LANGUAGE;
  const copy = wikiCopy(code);
  return shareMetadata({
    title: copy.metaTitle,
    description: copy.metaDescription,
    canonical: "/wiki",
    url: `${SITE_URL}/wiki`,
    code,
    separator: " · ",
  });
}

export default function WikiPage({ lang = DEFAULT_LANGUAGE }) {
  const data = buildWikiData(lang);
  const { copy, categories, entries, quickQueries } = data;
  const jsonLd = {
    "@context": "https://schema.org",
    "@type": "DefinedTermSet",
    name: `${copy.metaTitle} · ${BRAND_NAME}`,
    description: copy.metaDescription,
    url: `${SITE_URL}/wiki`,
    inLanguage: localeOf(data.lang),
    hasDefinedTerm: entries.map((entry) => ({
      "@type": "DefinedTerm",
      name: entry.title,
      termCode: entry.notation,
      description: entry.summary,
      url: `${SITE_URL}/wiki#${encodeURIComponent(entry.id)}`,
    })),
  };

  return (
    <LegalShell path="/wiki" lang={data.lang}>
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: safeJsonLd(jsonLd) }}
      />
      <article className="wiki-page">
        <header className="wiki-head">
          <div className="wiki-head-copy">
            <h1 className="wiki-title">{copy.title}</h1>
            <p className="wiki-lede">{copy.intro}</p>
          </div>
          <p className="wiki-head-meta">
            {interpolate(copy.statsMeta, {
              entries: entries.length,
              categories: categories.length,
            })}
          </p>
        </header>

        <WikiExplorer
          categories={categories}
          entries={entries}
          quickQueries={quickQueries}
          copy={copy}
        />
      </article>
    </LegalShell>
  );
}
