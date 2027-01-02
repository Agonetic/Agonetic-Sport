// How to add Agonetic Sport to the AI a person already uses (/plugins), served only while the MCP server is on
// (services/account-switch.js, `mcp`): one line an application, and what it can read. The stores ask for this page as the
// plugins' documentation (plugins/README.md). A server component, outside the data providers as the plans' page.
import Link from "next/link";
import { PLUGINS } from "../../../shared/plugins.js";
import { BRAND_NAME, BRAND_SHARE_IMAGE, SITE_URL } from "../brand-config.js";
import CopyButton from "../components/CopyButton.jsx";
import LegalShell from "../components/LegalShell.jsx";
import { legalIdentity } from "../content/legal-identity.js";
import { DEFAULT_LANGUAGE, LANGUAGE_META } from "../i18n/config.js";
import { pluginsCopy } from "../i18n/plugins-server.js";
import { PLANS_PATH, paywallMode } from "../services/plan-access.js";
import "../legal.css";
import s from "./PluginsPage.module.css";

export const PLUGINS_PATH = "/plugins";
// On the private beta, the server's own (services/account-switch.js, buildFlags).
export const MCP_ADDRESS =
  process.env.NEXT_PUBLIC_VEGA_MCP_ADDRESS || `${SITE_URL}/mcp`;

export function pluginsMetadata(lang = DEFAULT_LANGUAGE) {
  const { title, metaDescription } = pluginsCopy(lang);
  return {
    title,
    description: metaDescription,
    alternates: { canonical: PLUGINS_PATH },
    openGraph: {
      type: "website",
      locale: LANGUAGE_META[lang]?.ogLocale || "fr_FR",
      siteName: BRAND_NAME,
      title: `${title} · ${BRAND_NAME}`,
      description: metaDescription,
      url: `${SITE_URL}${PLUGINS_PATH}`,
      images: [{ url: BRAND_SHARE_IMAGE, width: 1200, height: 630 }],
    },
  };
}

export default function PluginsPage({ lang = DEFAULT_LANGUAGE }) {
  const copy = pluginsCopy(lang);
  return (
    <LegalShell path={PLUGINS_PATH} lang={lang}>
      <div className={s.page}>
        <h1>{copy.title}</h1>
        <p className={s.lead}>{copy.lead}</p>
        {PLUGINS.map(({ id, name, listing, add, paste }) => {
          const own = copy.apps[id];
          const href = listing ?? add?.(MCP_ADDRESS);
          return (
            <section key={id} className={s.app} aria-labelledby={`app-${id}`}>
              <div>
                <h2 id={`app-${id}`}>{name ?? own.name}</h2>
                {own.note && <small>{own.note}</small>}
                {!href && <code>{MCP_ADDRESS}</code>}
              </div>
              <ol>
                {(listing ? copy.listed : own.steps).map((step) => (
                  <li key={step}>{step}</li>
                ))}
              </ol>
              <div className={s.actions}>
                {/* Claude and a store's page need no address: only the others ask the person to paste it. */}
                {paste && !listing && (
                  <CopyButton
                    className={s.pill}
                    text={MCP_ADDRESS}
                    label={copy.copy}
                    done={copy.copied}
                  />
                )}
                {href && (
                  <a
                    className={`${s.pill} ${id === "claude" || listing ? s.main : ""}`}
                    href={href}
                    target="_blank"
                    rel="noreferrer"
                  >
                    {listing ? copy.openListing : own.action}
                  </a>
                )}
              </div>
            </section>
          );
        })}
        <section className={s.more}>
          <h2>{copy.askTitle}</h2>
          <ul>
            {copy.examples.map((example) => (
              <li key={example}>{example}</li>
            ))}
          </ul>
        </section>
        <section className={s.more}>
          <h2>{copy.dataTitle}</h2>
          {copy.data.map((text) => (
            <p key={text}>{text}</p>
          ))}
          <p className={s.links}>
            {paywallMode() && (
              <Link prefetch={false} href={PLANS_PATH}>
                {copy.plans}
              </Link>
            )}
            <Link prefetch={false} href="/confidentialite">
              {copy.privacy}
            </Link>
            {/* The stores ask for an address where people get help. */}
            {legalIdentity.contactEmail && (
              <a href={`mailto:${legalIdentity.contactEmail}`}>
                {legalIdentity.contactEmail}
              </a>
            )}
          </p>
        </section>
      </div>
    </LegalShell>
  );
}
