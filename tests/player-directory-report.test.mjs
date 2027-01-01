// docs/FAILURE_MODES_SITE_SPEED.md, SL-4: the first player's report reads the players of the same position only once it
// is near the screen, and shows its place until then, never "sample too small".
import test from "node:test";
import assert from "node:assert/strict";
import {
  compile,
  defaultI18nContext,
  React,
  renderToStaticMarkup,
  src,
} from "./support/render-component.mjs";

const Nothing = () => null;
test("the player filter describes the selected basis for counts and keeps ratios in percent", async () => {
  const filters = {};
  const advanced = await src("services/advanced-filters.js");
  const { AdvancedPanel } = await compile("components/AdvancedFilters.jsx", {
    "../hooks/FootballContext.jsx": { useFootballFilters: () => ({ filters }), useFootballData: () => ({}) },
    "../services/advanced-filters.js": advanced,
    "../i18n/I18nProvider.jsx": { useI18n: () => ({ t: (key) => key }) },
    "./PlanGate.jsx": ({ children }) => children,
    "./Icon.jsx": Nothing,
    "./UI.jsx": { Segments: Nothing },
    "./SelectPill.jsx": ({ value, options }) => options.find((option) => option.value === value).label,
  });
  const panel = (basis, keys) => {
    filters.basis = basis;
    filters.advanced = { ...advanced.EMPTY_ADVANCED, conditions: keys.map((key) => ({ key, min: 1 })) };
    return renderToStaticMarkup(React.createElement(AdvancedPanel));
  };
  assert.match(panel("per90", ["goals"]), /filters\.avgPer90/);
  assert.match(panel("perMatch", ["goals"]), /filters\.avgPerMatch/);
  const total = panel("total", ["goals", "passAccuracy"]);
  assert.match(total, /players\.basisTotal/);
  assert.match(total, /filters\.passAccuracyPct/);
  assert.doesNotMatch(total, /filters\.avgPer/);
  const ratio = panel("total", ["passAccuracy"]);
  assert.match(ratio, /filters\.passAccuracyPct/);
  assert.doesNotMatch(ratio, /players\.basisTotal|filters\.avgPer/);
});

const reads = [];
let language = defaultI18nContext;
let sortKeys;
let near = false,
  answer = { loading: false };
const { default: PlayerDirectory } = await compile(
  "components/PlayerDirectory.jsx",
  {
    "../i18n/I18nProvider.jsx": { useI18n: () => language },
    "next/link": {
      __esModule: true,
      default: ({ children }) => React.createElement("a", null, children),
    },
    "next/navigation": { useSearchParams: () => new URLSearchParams() },
    "../hooks/useEntryState.js": { keptState: () => null },
    "../hooks/FootballContext.jsx": {
      useFootball: () => ({
        compactMode: true,
        season: "2026/2027",
        manifest: { publicationVersion: "7" },
        allCompetitions: [],
        data: { teams: [] },
        href: (path) => path,
      }),
    },
    // As the real one, a read not asked for is waiting (resources.js).
    "../hooks/useCompactRead.js": {
      __esModule: true,
      default: (kind, params, options) => {
        reads.push({ kind, enabled: options.enabled });
        return options.enabled ? answer : { loading: true };
      },
    },
    "../hooks/ResearchContext.jsx": {
      useResearch: () => ({
        ready: true,
        isComparing: () => false,
        data: { comparison: [], settings: { columns: [] } },
      }),
    },
    "../hooks/useFantasySquads.js": {
      __esModule: true,
      default: () => ({ hasFantasyPlayers: false, badgesForPlayer: () => [] }),
    },
    "../hooks/useVisibleIntent.js": {
      __esModule: true,
      default: (key, enabled) => [() => {}, Boolean(enabled && near)],
    },
    "./FantasyBadge.jsx": { FantasyBadges: Nothing },
    "./PageFeedback.jsx": { __esModule: true, default: Nothing },
    "../services/research-storage.js": {
      DEFAULT_COLUMNS: [],
      playerSelection: () => ({}),
      comparisonKey: () => "",
    },
    "../services/scouting.js": { SCOUT_METRICS: {}, profileValue: () => null },
    "../services/directory-report.js": await src(
      "services/directory-report.js",
    ),
    "../services/format.js": await src("services/format.js"),
    "../services/season-player.js": { aggregateSeasonPlayers: () => [] },
    "./UI.jsx": {
      Empty: Nothing,
      Media: Nothing,
      Pager: Nothing,
      Segments: Nothing,
      Skeleton: () => React.createElement("i", { className: "waiting" }),
    },
    "./HomeCommon.jsx": { clubLabel: String },
    "./ToolLink.jsx": { ToolLink: Nothing },
    "./Icon.jsx": { __esModule: true, default: Nothing },
    "./SelectPill.jsx": { __esModule: true, default: ({ controlId, options }) => {
      if (controlId === "pd-sort") sortKeys = options.map(({ value }) => value);
      return null;
    } },
    "../services/player-form.js": { FORM_FILTERS: [], formFilter: () => "all" },
    "lucide-react": { Ellipsis: Nothing },
    "./SettingsPicker.jsx": { __esModule: true, default: ({ children }) => children() },
    "../services/compact-reads.js": {
      compactGeneration: () => "7",
      playerReadParams: (f, params) => params,
      cohortGroupParams: () => ({}),
    },
    "../services/player-leaderboard.js": {
      MINUTE_THRESHOLDS: [],
      PLAYER_RANKINGS: {},
    },
    "./ResearchUI.jsx": {
      BookmarkButton: Nothing,
      MetricInfo: Nothing,
      MetricPicker: Nothing,
      SavedViews: Nothing,
    },
    "../services/resources.js": { useResource: () => ({ loading: false }) },
  },
);
const profile = {
  id: "p_aaaaaa",
  name: "Ada",
  leagueIds: ["l_1"],
  teamIds: ["t_1"],
  role: { group: "forward" },
  stats: {},
};
const render = (subject = profile) => {
  reads.length = 0;
  const rows = [{ playerId: subject.id, name: "Ada", profile: subject }];
  const html = renderToStaticMarkup(
    React.createElement(PlayerDirectory, {
      rows,
      summaryRows: [],
      sort: { key: "goals" },
      mode: "total",
    }),
  );
  return { html, asked: reads.some((read) => read.enabled) };
};

test("the player report keeps its sort menu order and blank measurements", () => {
  const { html } = render();
  assert.deepEqual(sortKeys, ["goals", "xg", "assists", "xa", "grade", "score", "finishingDelta"]);
  assert.match(html, /<td[^>]*>—<\/td>/);
});

test("the directory names the total appearances even when just one has a measurement", () => {
  const tooltip = matches => render({ ...profile, matches, stats: { goals: { count: 1, sum: 0 } } }).html;
  assert.match(tooltip(1), /title="1 \/ 1 match renseigné"/);
  assert.match(tooltip(2), /title="1 \/ 2 matchs renseignés"/);
});

test("far from the screen, the report keeps its place and reads nothing", () => {
  near = false;
  const { html, asked } = render();
  assert.equal(asked, false);
  assert.match(html, /class="waiting"/);
  assert.doesNotMatch(html, /pd-empty/);
});

test("an unclassified player shows the sample fallback without waiting for a disabled request", () => {
  near = true;
  const { html, asked } = render({ ...profile, role: null });
  assert.equal(asked, false);
  assert.doesNotMatch(html, /class="waiting"/);
  assert.match(html, /pd-empty/);
});

test("near the screen, the report reads its players, then shows them", () => {
  near = true;
  answer = { loading: true };
  const waiting = render();
  assert.equal(waiting.asked, true);
  assert.match(waiting.html, /class="waiting"/);
  answer = { loading: false, value: { data: { players: [] } } };
  assert.doesNotMatch(render().html, /class="waiting"/);
});

test("the position title keeps the peer count independent of the role's grammatical form", async () => {
  const { loadMessages, translate } = await import("../dashboard/frontend/src/i18n/engine.js");
  near = true;
  const defender = {
    ...profile,
    role: { group: "D" },
    matches: 3,
    minutes: 270,
    stats: { passesAccurate: { sum: 100, count: 3, minutes: 270 } },
    ratios: {},
  };
  try {
    for (const [lang, noun] of [["ru", "защитники"], ["de", "Verteidiger"]]) {
      const pack = await loadMessages(lang);
      language = { ...defaultI18nContext, lang, t: (key, vars) => translate(pack, key, vars, lang) };
      for (const count of [30, 31, 32, 34, 35, 41]) {
        const players = Array.from({ length: count }, (_, i) => ({
          profile: i ? { ...defender, id: "p_" + i } : defender,
        }));
        answer = { value: { data: { players } } };
        const { html } = render(defender);
        const titles = Array.from(html.matchAll(/class="pd-rate" title="([^"]+)"/g), (match) => match[1]);
        assert.ok(titles.some((title) => title.startsWith(noun + " (" + count + ") · ")), JSON.stringify(titles));
      }
    }
  } finally {
    language = defaultI18nContext;
  }
});
