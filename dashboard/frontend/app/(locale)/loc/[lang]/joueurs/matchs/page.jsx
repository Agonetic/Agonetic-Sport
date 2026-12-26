import "../../../../../../src/research.css";
import Page from "../../../../../../src/views/PlayerMatchesPage.jsx";
import Providers from "../../../../../providers.jsx";
import {
  DEFAULT_LANGUAGE,
  normalizeLanguage,
} from "../../../../../../src/i18n/config.js";

export const revalidate = 300;

const TITLES = Object.freeze({
  fr: "Matchs du joueur",
  en: "Player matches",
  es: "Partidos del jugador",
  de: "Spiele des Spielers",
  it: "Partite del giocatore",
  nl: "Wedstrijden van de speler",
  pt: "Jogos do jogador",
  ru: "Матчи игрока",
});

export async function generateMetadata({ params }) {
  const lang = normalizeLanguage((await params)?.lang) || DEFAULT_LANGUAGE;
  return {
    title: TITLES[lang] || TITLES.fr,
    alternates: { canonical: "/joueurs/matchs" },
  };
}

// Without data of its own, it waits for the layout's manifest; a season's list has its page with it (./e/[id]).
export default function PlayerMatchesShell() {
  return (
    <Providers scoped>
      <Page />
    </Providers>
  );
}
