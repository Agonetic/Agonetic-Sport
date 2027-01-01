// app/api/rapport/image/route.jsx as Next runs it, for the unit tests: compiled with its drawing, fonts and portraits
// stubbed; its report reads (report-data.js) and its language helpers (cards-server.js) are the real ones.
import { compile } from "./render-component.mjs";
import * as reportData from "../../dashboard/frontend/src/server/report-data.js";
import * as reports from "../../dashboard/frontend/src/services/reports.js";
import { cardRouteStubs } from "./card-route.mjs";

/** The route's GET, and `drawn`: what each ImageResponse was asked to draw ({ id, n, lang } of the card). */
export async function compileImageRoute() {
  const drawn = [];
  const route = await compile("../app/api/rapport/image/route.jsx", {
    ...cardRouteStubs("../../../../src", (element, options) => drawn.push({ element, options })),
    "../../../../src/server/report-data.js": reportData,
    "../../../../src/server/report-cards.jsx": {
      card: (report, n, images, lang) => ({ id: report.id, n, lang }),
      cardImages: () => [],
      HEIGHT: 1350,
      WIDTH: 1080,
    },
    "../../../../src/i18n/server-messages.js": await import("../../dashboard/frontend/src/i18n/server-messages.js"),
    "../../../../src/services/reports.js": reports,
  });
  return { GET: route.GET, drawn };
}
