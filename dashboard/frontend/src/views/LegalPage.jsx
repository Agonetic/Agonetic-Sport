// The legal pages (/confidentialite, /conditions-utilisation, /conditions-generales-de-vente and its regional versions): the
// title, « En bref », the Sommaire and the numbered sections, all on the text's own axis. The text lives in src/content/legal-*.jsx;
// this view only lays it out. A text written in English (`language: "en"`, the UK, US and international terms of sale)
// keeps its own typography, is marked lang="en", and carries a notice when read in another language.
// A server component: the whole page is in the server's HTML; only the Sommaire's marking runs in the browser.
import "../legal.css";
import Link from "next/link";
import LegalShell from "../components/LegalShell.jsx";
import LegalToc from "../components/LegalToc.jsx";
import { frenchText, typeset } from "../components/Legal.jsx";
import {
  missingLegalFields,
  missingSaleFields,
} from "../content/legal-identity.js";
import { SALE_TERMS_REGIONS } from "../content/legal-regions.js";
import { DEFAULT_LANGUAGE } from "../i18n/config.js";
import {
  formatLegalDate,
  legalChrome,
  legalPageCopy,
  legalRegionLabels,
  legalSiblingTitle,
} from "../i18n/legal-server.js";

const same = (value) => value;
/** The typography of a text: French rules for the French texts, the text as written for the English ones. */
const typographyOf = (page) =>
  page.language === "en"
    ? { text: same, tree: same }
    : { text: frenchText, tree: typeset };

import { SITE_URL as SITE } from "../brand-config.js";

/** The page's metadata: title, description, canonical (the bare address, the one given to Google). */
export function legalMetadata(page, lang = DEFAULT_LANGUAGE) {
  const localized = legalPageCopy(page.path, lang);
  const { text } = typographyOf(page);
  const title = localized ? localized.title : text(page.title),
    description = localized ? localized.description : text(page.description);
  return {
    title,
    description,
    alternates: { canonical: page.path },
    openGraph: {
      title,
      description,
      url: `${SITE}${page.path}`,
      type: "article",
    },
  };
}

export default function LegalPage({ page: source, lang = DEFAULT_LANGUAGE }) {
  const chrome = legalChrome(lang);
  const localized = legalPageCopy(source.path, lang);
  const { text, tree } = typographyOf(source);
  const english = source.language === "en";
  // Said where the text is not in the page's language: it is read aloud and hyphenated in its own.
  const written = english ? "en" : DEFAULT_LANGUAGE;
  const textLang = written === lang ? undefined : written;
  // Which notice goes with the text: an English text read in another language says the English is binding; a
  // French text read in another language says the French is.
  const languageNotice = english
    ? lang === "en"
      ? ""
      : chrome.englishNotice
    : chrome.referenceNotice;
  // The terms of sale show the « Version » switcher between their regional versions.
  const regions = SALE_TERMS_REGIONS.some((r) => r.path === source.path)
    ? legalRegionLabels(lang)
    : null;
  // The text as written in src/content, set in French typography (Legal.jsx); chrome, metadata and summary facts are localized server-side.
  const page = {
    ...source,
    title: localized ? localized.title : text(source.title),
    intro: localized?.intro ? localized.intro : tree(source.intro),
    siblings: source.siblings.map((sibling) => ({
      ...sibling,
      title:
        lang === "fr"
          ? frenchText(sibling.title)
          : legalSiblingTitle(sibling.path, frenchText(sibling.title), lang),
    })),
    facts: (source.facts || []).map((fact, index) => ({
      ...fact,
      label: localized?.facts?.[index]?.[0] || text(fact.label),
      value: localized?.facts?.[index]?.[1] || text(fact.value),
    })),
    sections: source.sections.map((section) => ({
      ...section,
      title: text(section.title),
      short: section.short && text(section.short),
      body: tree(section.body),
    })),
  };
  const numbers = new Map(
    page.sections.map((section, index) => [section.id, index + 1]),
  );
  const items = page.sections.map((section) => ({
    id: section.id,
    number: numbers.get(section.id),
    // The Sommaire takes the short form of a long title.
    title: section.short || section.title,
  }));
  // The sales terms (`saleFields`) also wait for their own facts: SIRET, VAT, mediator, prices.
  const provisional =
    missingLegalFields().length > 0 ||
    (source.saleFields && missingSaleFields().length > 0);
  return (
    <LegalShell path={page.path} lang={lang}>
      <article className="legal">
        <header className="legal-head">
          <h1 className="legal-title" lang={localized ? undefined : textLang}>
            {page.title}
          </h1>
          {page.intro && (
            <p
              className="legal-intro"
              lang={localized?.intro ? undefined : textLang}
            >
              {page.intro}
            </p>
          )}
          <div className="legal-side">
            <p className="legal-meta">
              {chrome.updatedOn}{" "}
              <time dateTime={page.updated}>
                {formatLegalDate(page.updated, lang)}
              </time>
            </p>
            {provisional && (
              <p className="legal-meta" data-legal-provisional="">
                {chrome.provisional}
              </p>
            )}
            {regions && (
              <nav
                className="legal-regions"
                aria-label={regions.label}
                data-legal-regions=""
              >
                <span className="legal-label">{regions.label}</span>
                {SALE_TERMS_REGIONS.map((region) => (
                  <Link
                    prefetch={false}
                    key={region.id}
                    href={region.path}
                    aria-current={
                      region.path === source.path ? "page" : undefined
                    }
                  >
                    {regions[region.id]}
                  </Link>
                ))}
              </nav>
            )}
          </div>
          {page.facts.length > 0 && (
            <section
              className="legal-facts"
              aria-labelledby="legal-facts-title"
            >
              <h2 id="legal-facts-title" className="legal-label">
                {chrome.inBrief}
              </h2>
              <ul>
                {page.facts.map(({ label, value, section }) => (
                  <li key={label}>
                    <a href={`#${section}`}>
                      <span className="legal-fact-label">{label}</span>{" "}
                      <span className="legal-fact-value">{value}</span>
                    </a>
                  </li>
                ))}
              </ul>
            </section>
          )}
          {languageNotice && (
            <p className="legal-notice" data-legal-language-notice="">
              {languageNotice}
            </p>
          )}
        </header>

        <div className="legal-body" data-legal-text="" lang={textLang}>
          <LegalToc items={items} />
          <div className="legal-text">
            {page.sections.map((section) => (
              <section
                key={section.id}
                className="legal-section"
                aria-labelledby={section.id}
              >
                <h2 id={section.id} data-legal-section="">
                  <span className="legal-num">{numbers.get(section.id)}</span>
                  <span className="legal-heading">{section.title}</span>
                </h2>
                <div className="legal-prose">{section.body}</div>
              </section>
            ))}
          </div>
        </div>

        <p className="legal-siblings">
          {page.siblings.map((sibling) => (
            <Link
              prefetch={false}
              key={sibling.path}
              className="legal-sibling"
              href={sibling.path}
            >
              {sibling.title}
            </Link>
          ))}
        </p>
      </article>
    </LegalShell>
  );
}
