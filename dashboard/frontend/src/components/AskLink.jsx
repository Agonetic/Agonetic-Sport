/* « Demander à l'IA » on a player's or a match's page: the assistant, its question already written. What the question is
 * about goes in the address, and the assistant's page writes it in the reader's language (services/assistant-about.js),
 * so these pages carry no text of it. Nothing while the assistant is off. */
import Link from "next/link";
import Icon from "./Icon.jsx";
import { useI18n } from "../i18n/I18nProvider.jsx";
import { assistantOn } from "../services/account-switch.js";

/** `about`: { player, club?, season? } or { home, away, date, next? }. `compact`: a top-bar icon. */
export default function AskLink({ about, compact = false }) {
  const { t } = useI18n();
  if (!assistantOn()) return null;
  const known = Object.entries(about).filter(([, value]) => value);
  return (
    <Link
      prefetch={false}
      className={compact ? "icon-button" : "button button-secondary"}
      href={`/assistant?${new URLSearchParams(known)}`}
      aria-label={compact ? t("nav.ask") : undefined}
      title={compact ? t("nav.ask") : undefined}
    >
      <Icon name="ask" />
      {!compact && t("nav.ask")}
    </Link>
  );
}
