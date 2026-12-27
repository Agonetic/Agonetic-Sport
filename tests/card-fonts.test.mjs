// docs/audits/2026-12-27/FAILURE_MODES_CARD_FONTS.md, CF-1 to CF-4: the share images and the images of a report are
// written with the site's own font files. Drawn here for real (next/og); any call outside is counted, and fails.
import test, { after, before } from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import path from "node:path";
import { createRequire } from "node:module";
import { React, compile, root } from "./support/render-component.mjs";
import * as brandConfig from "../dashboard/frontend/src/brand-config.js";
import * as brandMark from "../dashboard/frontend/src/brand-mark.js";
import * as format from "../dashboard/frontend/src/services/format.js";
import * as curveBadges from "../dashboard/frontend/src/services/curve-badges.js";
import * as reports from "../dashboard/frontend/src/services/reports.js";
import * as grades from "../dashboard/frontend/src/services/grades.js";
import * as cardsServer from "../dashboard/frontend/src/i18n/cards-server.js";
import * as countries from "../dashboard/frontend/src/i18n/countries.js";
import * as address from "../dashboard/frontend/src/server/share-image-address.js";
import * as reportData from "../dashboard/frontend/src/server/report-data.js";
import { resolveEntityId } from "../dashboard/frontend/src/server/entity-bootstrap.js";
import { SUPPORTED_LANGUAGES } from "../dashboard/frontend/src/i18n/config.js";

const { ImageResponse } = createRequire(
  path.join(root, "dashboard/package.json"),
)("next/og");
const FONTS = path.join(root, "dashboard/frontend/src/server/fonts");
const shared = {
  "node:fs/promises": {
    readFile: (file) => readFile(path.join(FONTS, path.basename(file))),
  },
  "node:path": path,
  "../brand-mark.js": brandMark,
  "../brand-config.js": brandConfig,
  "../services/format.js": format,
  "../services/curve-badges.js": curveBadges,
  "../services/reports.js": reports,
  "../services/grades.js": grades,
  "../i18n/cards-server.js": cardsServer,
  "../i18n/countries.js": countries,
};
const noPicture = { fetchCardImageDataUrl: async () => null };
const ogCards = await compile("server/og-cards.jsx", shared);
const reportCards = await compile("server/report-cards.jsx", shared);

/** What a route hands to its drawing, and the drawing itself. */
let fonts;
class Drawing extends ImageResponse {
  constructor(element, options) {
    super(element, options);
    fonts = options.fonts;
  }
}

const SEO = {
  player: { name: "Luka Vušković", club: "Beşiktaş", position: "Défenseur central" },
  club: { name: "KS Raków Częstochowa", league: "Ekstraklasa", country: "PL" },
  match: { homeName: "Győri ETO FC", awayName: "ŠK Slovan Bratislava", homeScore: 1, awayScore: 0, date: "2026-12-20", league: "NB I" },
};
const share = await compile("../app/api/og/route.jsx", {
  ...shared,
  "next/og": { ImageResponse: Drawing },
  "../../../src/server/entity-bootstrap.js": {
    resolveEntityId,
    prepareEntityBootstrap: async (kind) => ({ entityReady: { season: "2026/2027", seo: SEO[kind] } }),
  },
  "../../../src/server/og-cards.jsx": ogCards,
  "../../../src/server/share-image-address.js": address,
  "../../../src/i18n/cards-server.js": cardsServer,
  "../../../src/server/safe-card-image.js": noPicture,
});

const match = reportData.buildMatchReport({
  id: "m_aaaaa1",
  match: { data: { date: "2026-12-20", status: "finished", score_home: 1, score_away: 0,
    home_team: { id: "t_aaaaa1", name: "Győri ETO FC" }, away_team: { id: "t_aaaaa2", name: "ŠK Slovan Bratislava" } } },
  forecast: { forecast: { home: 0.5, draw: 0.3, away: 0.2 } },
});
const image = await compile("../app/api/rapport/image/route.jsx", {
  ...shared,
  "next/og": { ImageResponse: Drawing },
  "../../../../src/server/report-data.js": { ...reportData, sharedReport: async () => match },
  "../../../../src/server/report-cards.jsx": reportCards,
  "../../../../src/i18n/cards-server.js": cardsServer,
  "../../../../src/server/safe-card-image.js": noPicture,
  "../../../../src/services/reports.js": reports,
});

let asked = [];
const real = { fetch: globalThis.fetch, error: console.error };
before(() => {
  globalThis.fetch = async (url) => {
    if (String(url).startsWith("data:")) return real.fetch(url); // the drawing's own code
    asked.push(String(url));
    throw new Error("nothing outside answers");
  };
  console.error = () => {}; // the drawing says each font it could not have
});
after(() => {
  globalThis.fetch = real.fetch;
  console.error = real.error;
});

async function png(response) {
  asked = [];
  assert.equal(response.status, 200);
  const bytes = Buffer.from(await response.arrayBuffer());
  assert.equal(bytes.subarray(1, 4).toString(), "PNG");
  return bytes;
}
const draw = (text, fontWeight) =>
  png(new ImageResponse(
    React.createElement("div", { style: { display: "flex", flexWrap: "wrap", fontFamily: "Inter", fontSize: 40, fontWeight } }, text),
    { width: 800, height: 600, fonts },
  ));

test("CF-1 a share image is drawn without a call outside: names with rare letters, Russian", async () => {
  for (const [kind, id] of [["player", "p_aaaaa1"], ["club", "t_aaaaa1"], ["match", "m_aaaaa1"]])
    for (const lang of ["fr", "ru"]) {
      await png(await share.GET(new Request(`https://site.test${address.shareImageUrl(kind, id, "2026/2027", lang)}`)));
      assert.deepEqual(asked, [], `${kind} ${lang}`);
    }
});

test("CF-2 the images of a report too, the tick of the result included", async () => {
  for (const n of [1, 5])
    for (const lang of ["fr", "ru"]) {
      await png(await image.GET(new Request(`https://site.test${reports.reportImageUrl("m_aaaaa1", n, undefined, lang)}`)));
      assert.deepEqual(asked, [], `${n} ${lang}`);
    }
});

test("CF-3 both routes' files hold every letter of the images' texts, in the eight languages", async () => {
  const letters = new Set(SUPPORTED_LANGUAGES.flatMap((lang) => [...JSON.stringify(cardsServer.cardCopy(lang))]));
  assert.ok(letters.size > 100 && letters.has("я") && letters.has("ã"));
  for (const route of [
    () => share.GET(new Request(`https://site.test${address.shareImageUrl("club", "t_aaaaa1", null, "fr")}`)),
    () => image.GET(new Request("https://site.test/api/rapport/image?id=m_aaaaa1&n=1&lang=fr")),
  ]) {
    await png(await route());
    await draw([...letters].join(""), 400);
    assert.deepEqual(asked, []);
  }
});

test("CF-4 a rare letter is drawn, not an empty box, and it is bold in a bold name", async () => {
  await png(await share.GET(new Request(`https://site.test${address.shareImageUrl("club", "t_aaaaa1", null, "fr")}`)));
  for (const [letter, other] of [["ć", "đ"], ["Ж", "Щ"]]) {
    const bold = await draw(letter, 700);
    assert.notDeepEqual(bold, await draw(other, 700), `${letter} and ${other}`);
    assert.notDeepEqual(bold, await draw(letter, 400), letter);
  }
});
