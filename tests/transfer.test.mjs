// « S'il signe là » on the site (docs/FAILURE_MODES_SIGNING.md, S9 and S13): what the page works out from the API's answer,
// and its texts.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { percent, price } from "../backend/api/src/signing.mjs";
import { chanceAt, spread, stack } from "../dashboard/frontend/src/services/transfer.js";

const SRC = new URL("../dashboard/frontend/", import.meta.url);
const read = (path) => readFileSync(new URL(path, SRC), "utf8");

test("TR-1 the chance at each price is the API's, to the unit", () => {
  const fee = [-0.0963, -0.0141, 0.1217, 0.4332];
  for (const z of [-4, -0.7, 0.2, 1.4, 5])
    for (let millions = 0; millions <= 80; millions++)
      assert.equal(chanceAt([fee[0], fee[2], fee[3]], z, millions), percent(z + price(fee, millions)), `${z} ${millions}`);
});

test("TR-2 a season above half the minutes is right of the middle, the others left, and none is lost", () => {
  const shares = [0, 3, 49, 50, 50, 51, 51, 74, 100];
  for (const bins of [24, 40]) {
    const places = stack(shares, bins);
    assert.equal(new Set(places.map(String)).size, shares.length, "one place each");
    places.forEach(([column, height], i) => {
      assert.ok(column >= 0 && column < bins && height >= 0);
      assert.equal(column >= bins / 2, shares[i] > 50, `${shares[i]} on ${bins}`);
    });
  }
});

function checkCrests(marks, frame) {
  const [left, top, right, bottom] = frame;
  const chosen = [marks[0].x, marks[0].y];
  const out = spread(marks, frame);
  assert.equal(out.length, marks.length);
  assert.deepEqual([out[0].x, out[0].y], chosen);
  let covered = 0;
  out.forEach((a, i) => {
    assert.ok(a.x >= left + a.r && a.x <= right - a.r && a.y >= top + a.r && a.y <= bottom - a.r);
    for (const b of out.slice(i + 1)) covered = Math.max(covered, a.r + b.r - Math.hypot(a.x - b.x, a.y - b.y));
  });
  assert.ok(covered < 6, `${covered} px over each other`);
}

test("TR-3 the crests do not cover each other, stay in the frame, and the chosen one keeps its place", () => {
  const marks = Array.from({ length: 96 }, (_, i) => ({ x: 300 + (i % 12) * 14, y: 200 + (i % 7) * 11, r: i ? 13 : 30, held: !i }));
  checkCrests(marks, [0, 0, 1200, 480]);
});

for (const [width, chances, rates] of [[338, 5, 3], [306, 6, 5]]) {
  test(`TR-3 one outlier leaves a dense corner of the ${width}px phone map legible`, () => {
    // At €80m, one club at 78% and all others below 10%, with the chance axis fixed at 90%.
    const low = 0.01, high = 0.12, pad = (high - low) * 0.07;
    const marks = Array.from({ length: 96 }, (_, i) => {
      const chance = i ? 3 + i % chances : 78;
      const rate = i ? low + i % rates / 100 : high;
      return {
        x: 62 + (chance / 90) * (width - 26 - 62),
        y: 426 - ((rate - (low - pad)) / (high + pad - (low - pad))) * 410,
        r: i ? 11 : 26,
        held: !i,
      };
    });
    checkCrests(marks, [36, 0, width, 426]);
  });
}

test("TR-4 every text the page asks for exists in every language", () => {
  const code = read("src/components/tools/Transfer.jsx");
  const asked = [...code.matchAll(/\btl\(\s*"([\w.-]+)"/g)].map(([, key]) => key);
  assert.ok(asked.length > 20);
  for (const file of readdirSync(new URL("public/i18n/tools/", SRC))) {
    const texts = JSON.parse(read(`public/i18n/tools/${file}`));
    for (const key of [...asked, "link.transfer", "ask.transfer"]) assert.ok(texts[key], `${file} ${key}`);
    // The keys built from the season's window.
    for (const span of ["winter", "summer"]) for (const key of ["until", "time", "window"]) assert.ok(texts[`transfer.${key}.${span}`], `${file} ${key} ${span}`);
  }
});

test("TR-5 without the plan the page asks for the open example, never for a player's own figures", () => {
  const code = read("src/components/tools/Transfer.jsx");
  assert.match(code, /open && player\s*\? `signing\?player=/);
  assert.equal(code.match(/signing\?player=/g).length, 1);
});

import { openPage } from "./support/drive-component.mjs";
import { tree } from "./support/render-tree.mjs";

test("TR-4 the map title follows the first available metric even with a partial fit", async t => {
  const data = {
    player: { team: { name: "From" } }, clubs: [{ id: "c", name: "To", z: 0 }],
    best: "c", fee: [0, 0, 0], dots: {}, stats: [], ideas: [], leagues: [],
  };
  const labels = {
    "transfer.chance": "Playing time", "transfer.map.goals": "Play or score",
    "transfer.map.passes": "Play or pass", "transfer.map.key_passes": "Play or create",
    "transfer.stat.goals": "Goals", "transfer.stat.passes": "Passes", "transfer.stat.key_passes": "Key passes",
    "transfer.stat.shots": "Shots", "transfer.stat.box_touches": "Touches in the box",
  };
  const { default: Transfer } = tree({
    "i18n/I18nProvider.jsx": { useI18n: () => ({ t: String }) },
    "i18n/tools.js": { useTools: () => ({ tl: key => labels[key] ?? key }) },
    "hooks/useAccess.js": { useAccess: () => "open" },
    "hooks/useCrestColours.js": () => ({}), "hooks/useBoxWidth.js": () => [],
    "hooks/useToolState.js": () => [{ joueur: "p", club: "c", prix: 0 }, () => {}],
    "hooks/useStaticRender.js": { useHydrated: () => true },
    "services/resources.js": { useResource: () => ({ value: data }) },
    "components/ToolView.jsx": () => null, "components/UI.jsx": {}, "components/PlanGate.jsx": {},
    "components/ClubPicker.jsx": {}, "components/IfOld.jsx": () => null,
    "components/SelectPill.jsx": () => null, "components/analysis-kit.jsx": {},
  })("components/tools/Transfer.jsx");
  const tool = await openPage(t).mount(Transfer().props.children[1].props.children.type);
  const heading = () => tool.find(el => el.props.aside).props.title;
  assert.equal(heading(), "Playing time");
  for (const [stat, text] of [
    ["goals", "Play or score"], ["passes", "Play or pass"], ["key_passes", "Play or create"],
    ["shots", "Shots"], ["box_touches", "Touches in the box"],
  ]) {
    data.stats = [stat, "passes"];
    await tool.render({});
    assert.ok(heading().includes(text), heading());
  }
});
