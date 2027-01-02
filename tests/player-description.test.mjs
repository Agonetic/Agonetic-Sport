import test from "node:test";
import assert from "node:assert/strict";
import {
  entityMetadata,
  entityJsonLd,
} from "../dashboard/frontend/src/server/seo.js";
import { cardPosition } from "../dashboard/frontend/src/i18n/cards-server.js";

const ready = (n) => ({
  seo: {
    name: "Alex",
    position: "Avant-centre",
    matches: n,
    goals: n,
    assists: n,
  },
});
for (const [lang, words] of Object.entries({
  fr: "1 match, 1 but, 1 passe décisive",
  en: "1 match, 1 goal, 1 assist",
  es: "1 partido, 1 gol, 1 asistencia",
  de: "1 Spiel, 1 Tor, 1 Vorlage",
  it: "1 partita, 1 gol, 1 assist",
  nl: "1 wedstrijd, 1 doelpunt, 1 assist",
  pt: "1 jogo, 1 gol, 1 assistência",
  ru: "матчей: 1, голов: 1, передач: 1",
})) {
  test(`the player description matches the image and the structured position in ${lang}`, () => {
    const position = cardPosition("centre_forward", lang);
    const metadata = entityMetadata("player", "p_217YMB", ready(1), lang);
    assert.equal(metadata.description, `${position} · ${words}.`);
    assert.equal(metadata.openGraph.description, metadata.description);
    assert.equal(metadata.twitter.description, metadata.description);
    assert.equal(
      entityJsonLd("player", "p_217YMB", ready(1), lang).jobTitle,
      position,
    );
    assert.equal(cardPosition("Avant-centre", lang), position);
  });
}

test("zero counts remain distinct from unknown scores and names outside the position list are kept", () => {
  const zero = ready(0);
  zero.seo.position = "Unlisted";
  assert.equal(
    entityMetadata("player", "p_217YMB", zero, "en").description,
    "Unlisted · 0 matches, 0 goals, 0 assists.",
  );
  assert.equal(
    entityMetadata("player", "p_217YMB", ready(2), "en").description,
    "Centre-forward · 2 matches, 2 goals, 2 assists.",
  );
  zero.seo.goals = null;
  assert.equal(
    entityMetadata("player", "p_217YMB", zero, "en").description,
    "Unlisted · 0 matches, 0 assists.",
  );
});
for (const [lang, words] of [
  ["fr", "0 match, 0 but, 0 passe décisive"],
  ["pt", "0 jogo, 0 gol, 0 assistência"],
]) {
  test(`measured zero uses the local count form in ${lang}`, () => {
    const { description } = entityMetadata(
      "player",
      "p_217YMB",
      ready(0),
      lang,
    );
    assert.equal(
      description,
      `${cardPosition("centre_forward", lang)} · ${words}.`,
    );
  });
}
