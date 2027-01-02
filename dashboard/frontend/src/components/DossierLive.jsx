"use client";
// The parts of a match dossier that need the browser: the crests and portraits, the clubs' colours read from their
// crests, the kick-off at the reader's hour, and the link to pass on. The rest is the server's (views/DossierPage.jsx).
import { useState } from "react";
import useCrestColours from "../hooks/useCrestColours.js";
import { firstOfMonth } from "../i18n/french-usage.js";
import {
  formatClock,
  formatLocalizedDate,
  useVisitorTimeZone,
} from "../i18n/formatters.js";

export { ClubCrest, PlayerAvatar } from "./UI.jsx";

export function DossierFrame({ home, away, children, ...rest }) {
  const colours = useCrestColours(home, away, { charts: false });
  return (
    <article style={colours} {...rest}>
      {children}
    </article>
  );
}

const LONG = {
  weekday: "long",
  day: "numeric",
  month: "long",
  year: "numeric",
};

/** Without its hour, a match has its day alone, the same everywhere. */
export function Kickoff({ date, kickoff, locale }) {
  const timeZone = useVisitorTimeZone();
  const dayOf = (value, zone) =>
    firstOfMonth(
      formatLocalizedDate(value, locale, { ...LONG, timeZone: zone }),
      locale,
    );
  if (!kickoff) return <time dateTime={date}>{dayOf(date, "UTC")}</time>;
  return (
    <time dateTime={kickoff}>
      {dayOf(kickoff, timeZone)}, {formatClock(kickoff, locale, timeZone)}
    </time>
  );
}

/** The phone's own share sheet; with a mouse, or where there is none, the link is copied. */
export function ShareDossier({ title, share, copied, className }) {
  const [isCopied, setCopied] = useState(false);
  async function pass() {
    const url = location.origin + location.pathname;
    if (matchMedia("(pointer: coarse)").matches && navigator.share)
      return navigator.share({ title, url }).catch(() => {});
    await navigator.clipboard.writeText(url);
    setCopied(true);
    setTimeout(() => setCopied(false), 2500);
  }
  return (
    <button
      type="button"
      className={className}
      data-no-early-tap=""
      onClick={() => pass().catch(() => {})}
    >
      <span aria-live="polite">{isCopied ? copied : share}</span>
    </button>
  );
}
