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
const fontsWith = (reader) => compile("server/card-fonts.js", {
  "node:fs/promises": reader,
  "node:path": path,
});
const shareRoute = async (reader, ImageResponse = Drawing) => compile("../app/api/og/route.jsx", {
  ...shared,
  "../../../src/server/card-fonts.js": await fontsWith(reader),
  "next/og": { ImageResponse },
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
const imageRoute = async (reader, ImageResponse = Drawing) => compile("../app/api/rapport/image/route.jsx", {
  ...shared,
  "../../../../src/server/card-fonts.js": await fontsWith(reader),
  "next/og": { ImageResponse },
  "../../../../src/server/report-data.js": { ...reportData, sharedReport: async () => match },
  "../../../../src/server/report-cards.jsx": reportCards,
  "../../../../src/i18n/cards-server.js": cardsServer,
    "../../../../src/i18n/server-messages.js": await import("../dashboard/frontend/src/i18n/server-messages.js"),
  "../../../../src/server/safe-card-image.js": noPicture,
  "../../../../src/services/reports.js": reports,
});

const localFonts = { readFile: (file) => readFile(path.join(FONTS, path.basename(file))) };
const share = await shareRoute(localFonts);
const image = await imageRoute(localFonts);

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

async function png(render) {
  asked = [];
  const response = await render();
  assert.equal(response.status, 200);
  const bytes = Buffer.from(await response.arrayBuffer());
  assert.equal(bytes.subarray(1, 4).toString(), "PNG");
  return bytes;
}
const draw = (text, fontWeight) =>
  png(() => new ImageResponse(
    React.createElement("div", { style: { display: "flex", flexWrap: "wrap", fontFamily: "Inter", fontSize: 40, fontWeight } }, text),
    { width: 800, height: 600, fonts },
  ));

// CF-3. Use exactly the files the route just handed to the real renderer.
async function checkAlphabet() {
  const letters = new Set(SUPPORTED_LANGUAGES.flatMap((lang) => [...JSON.stringify(cardsServer.cardCopy(lang))]));
  assert.ok(letters.size > 100 && letters.has("я") && letters.has("ã"));
  await draw([...letters].join(""), 400);
  assert.deepEqual(asked, []);
}

for (const [route, url] of [
  [shareRoute, address.shareImageUrl("player", "p_aaaaa1", "2026/2027", "fr")],
  [imageRoute, reports.reportImageUrl("m_aaaaa1", 1, undefined, "fr")],
]) {
  test(route.name + " retries failed font reads and shares only the successful load", async () => {
    let ready = false;
    const reads = [];
    const { GET } = await route({
      async readFile(file) {
        reads.push(file);
        if (!ready || !file.includes(path.join("frontend", "src", "server", "fonts"))) throw new Error("unavailable");
        return Buffer.from("font");
      },
    }, class extends Response {
      constructor(_, options) {
        super("PNG");
        assert.equal(options.fonts.length, 6);
      }
    });
    const request = () => GET(new Request("https://site.test" + url));
    const failure = await request();
    assert.equal(failure.status, 502);
    assert.match(failure.headers.get("cache-control"), /no-store/);
    ready = true;
    reads.length = 0;
    const pair = await Promise.all([request(), request()]);
    assert.deepEqual(pair.map((r) => r.status), [200, 200]);
    assert.equal((await request()).status, 200);
    assert.equal(reads.length, 12);
    assert.equal(new Set(reads).size, 12);
  });
}

test("CF-1 CF-3 CF-4 share cards draw rare names and bold letters without a call outside", async () => {
  for (const [kind, id] of [["player", "p_aaaaa1"], ["club", "t_aaaaa1"], ["match", "m_aaaaa1"]])
    for (const lang of ["fr", "ru"]) {
      fonts = undefined;
      await png(() => share.GET(new Request(`https://site.test${address.shareImageUrl(kind, id, "2026/2027", lang)}`)));
      assert.deepEqual(asked, [], `${kind} ${lang}`);
      assert.ok(fonts?.length, `${kind} ${lang}`);
    }
  await checkAlphabet();
  for (const [letter, other] of [["ć", "đ"], ["Ж", "Щ"]]) {
    const bold = await draw(letter, 700);
    assert.notDeepEqual(bold, await draw(other, 700), `${letter} and ${other}`);
    assert.notDeepEqual(bold, await draw(letter, 400), letter);
  }
});

test("CF-2 CF-3 report cards draw the result tick and every language without a call outside", async () => {
  for (const n of [1, 5])
    for (const lang of ["fr", "ru"]) {
      fonts = undefined;
      await png(() => image.GET(new Request(`https://site.test${reports.reportImageUrl("m_aaaaa1", n, undefined, lang)}`)));
      assert.deepEqual(asked, [], `${n} ${lang}`);
      assert.ok(fonts?.length, `${n} ${lang}`);
    }
  await checkAlphabet();
});
