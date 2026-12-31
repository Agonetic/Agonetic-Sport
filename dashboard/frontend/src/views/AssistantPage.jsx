// The assistant's page (/agon), served only when it is on (services/account-switch.js, `assistant`): the title and
// the conversation (components/AssistantChat.jsx). A server component, outside the data providers as the plans' page.
import AssistantChat from "../components/AssistantChat.jsx";
import LegalShell from "../components/LegalShell.jsx";
import s from "../components/AssistantChat.module.css";
import { DEFAULT_LANGUAGE } from "../i18n/config.js";
import { assistantCopy } from "../i18n/assistant-server.js";
import { ASSISTANT_PATH } from "../services/assistant-path.js";

export function assistantMetadata(lang = DEFAULT_LANGUAGE) {
  const { title, metaDescription } = assistantCopy(lang);
  return {
    title,
    description: metaDescription,
    alternates: { canonical: ASSISTANT_PATH },
    robots: { index: false },
  };
}

export default function AssistantPage({ lang = DEFAULT_LANGUAGE, isPast }) {
  const { metaDescription: _, closed: __, ...copy } = assistantCopy(lang);
  return (
    <LegalShell path={ASSISTANT_PATH} lang={lang}>
      <AssistantChat copy={copy} isPast={isPast} />
    </LegalShell>
  );
}

/** Seen from a country where the assistant is closed (services/assistant-country.js). */
export function AssistantClosedPage({ lang = DEFAULT_LANGUAGE }) {
  const { title, closed } = assistantCopy(lang);
  return (
    <LegalShell path={ASSISTANT_PATH} lang={lang}>
      <div className={s.shell}>
        <div className={s.page} data-empty>
          <header className={s.head}>
            <h1>
              {title}
              <span className={s.dot} aria-hidden="true" />
            </h1>
          </header>
          <p className={s.closed}>{closed}</p>
        </div>
      </div>
    </LegalShell>
  );
}
