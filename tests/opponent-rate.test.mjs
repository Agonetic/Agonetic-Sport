import assert from "node:assert/strict";
import test from "node:test";
import {
  compile,
  React,
  renderToStaticMarkup,
  src,
} from "./support/render-component.mjs";
import { loadServerDetails } from "../dashboard/frontend/src/i18n/details-server.js";
import { translateDetail } from "../dashboard/frontend/src/i18n/details-client.js";

test("the historical opponent rate covers measured minutes, while the totals count every meeting", async () => {
  const pack = await loadServerDetails("de");
  const td = (key, vars) => translateDetail(pack, key, vars);
  const skip = () => null;
  const { default: Players } = await compile("components/MatchKeyPlayers.jsx", {
    "next/link": ({ children }) => children,
    "./HomeCommon.jsx": { clubLabel: String },
    "../hooks/FootballContext.jsx": {
      useFootballData: () => ({ href: () => "/" }),
    },
    "./UI.jsx": {
      Card: ({ children }) => children,
      Segments: skip,
      PlayerAvatar: skip,
      Grade: skip,
    },
    "../i18n/I18nProvider.jsx": { useI18n: () => ({ t: String, td }) },
    "../services/format.js": await src("services/format.js"),
  });
  const render = (matches, xgiPer90) =>
    renderToStaticMarkup(
      React.createElement(Players, {
        match: { home: { name: "Alpha" }, away: { name: "Beta" } },
        rows: [
          {
            id: "p_aaaaa1",
            name: "A",
            side: "home",
            teamName: "Alpha",
            last5: [],
            vsOpponent: {
              matches,
              minutes: matches * 90,
              goals: 1,
              assists: 0,
              xgiPer90,
            },
          },
        ],
      }),
    );
  for (const n of [1, 2]) {
    const html = render(n, 0.31);
    assert.match(html, /<th[^>]*>xGI\/90 gg\. Geg\.<\/th>/);
    const title = html.match(/<td title="([^"]+)">0[,.]31<\/td>/)?.[1];
    assert.match(title, /xG \+ xA pro 90 erfasste Minuten/);
    assert.ok(title.includes(`Spiele ${n} · Tore 1 · Vorlagen 0`));
  }
  assert.match(render(2, null), /<td title="[^"]*Spiele 2[^"]*"[^>]*>—<\/td>/);
});
