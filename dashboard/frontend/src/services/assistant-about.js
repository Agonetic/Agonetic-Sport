/**
 * The question a page of the site opened the assistant with (components/AskLink.jsx), written from its address:
 * ?player=&club=&season= or ?home=&away=&date=&next=1. It is only ever put in the field: the reader sends it.
 */
import { translate } from "../i18n/engine.js";

const NAME_MAX = 80;
const DAY = /^\d{4}-\d{2}-\d{2}$/;

/** `texts`: the assistant's `about`. Null when the address asks nothing. */
export function questionAbout(search, texts, { lang, locale }) {
  const params = new URLSearchParams(search);
  const of = (key) =>
    params.get(key)?.replace(/\s+/g, " ").trim().slice(0, NAME_MAX) || null;
  const player = of("player"),
    club = of("club"),
    season = of("season"),
    home = of("home"),
    away = of("away"),
    date = of("date");
  if (player)
    return translate(
      texts,
      season ? "player" : "playerNow",
      { player: club ? `${player} (${club})` : player, season },
      lang,
    );
  if (!home || !away || !DAY.test(date) || Number.isNaN(Date.parse(date)))
    return null;
  const written = new Intl.DateTimeFormat(locale, {
    dateStyle: "long",
    timeZone: "UTC",
  }).format(new Date(date));
  const day = lang === "fr" ? written.replace(/^1 /, "1er ") : written;
  return translate(
    texts,
    params.has("next") ? "next" : "match",
    { match: `${home} – ${away}`, date: day },
    lang,
  );
}

/** The address once its question is asked: the season the visitor browses stays, as on every page. */
export function withoutQuestion(search) {
  const params = new URLSearchParams(search);
  for (const key of [
    "q",
    "new",
    "player",
    "club",
    "home",
    "away",
    "date",
    "next",
  ])
    params.delete(key);
  return params.size ? `?${params}` : "";
}
