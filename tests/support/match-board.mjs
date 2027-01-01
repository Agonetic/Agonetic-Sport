import { openPage } from "./drive-component.mjs";
import { tree } from "./render-tree.mjs";
import { React, defaultI18nStub } from "./render-component.mjs";
import { reviewShots } from "../../dashboard/frontend/src/services/match-summary.js";

const quiet = () => null;
const stubs = {
  "i18n/I18nProvider.jsx": defaultI18nStub,
  "i18n/tools.js": { useTools: () => ({ ready: true, tl: String }) },
  "hooks/useMatchPlayerStats.js": () => ({ data: [] }),
  "components/Icon.jsx": quiet, "components/PhoneFold.jsx": {},
  "components/ApiImage.jsx": quiet, "components/DirectMediaImage.jsx": quiet,
  "components/HomeCommon.jsx": { lastName: String },
  "services/resources.js": {},
};
const real = tree(stubs);
const ui = real("components/UI.jsx");
const grades = real("services/match-grades.js");
const team = (name) => ({ id: name, name, score: 0 });

export async function board(t, { width = 630, access = "open", shots = [], ratings = [], appearances = [], leaders = [], actionRead } = {}) {
  const match = { id: "m_tester", status: "finished", home: team("H"), away: team("A"), shots, leadingPlayers: leaders };
  const ranking = grades.gradesOf({ grades: ratings });
  const calls = [], opened = [];
  const load = tree({
    ...stubs,
    "hooks/useWidth.js": () => [null, width],
    "hooks/useAccess.js": { useAccess: () => access },
    "hooks/FootballContext.jsx": { useFootballData: () => ({ setPlayer: (id) => opened.push(id) }) },
    "hooks/useMatchSection.js": (_, section, enabled = true) => {
      if (enabled) calls.push(section);
      if (enabled && section === "advanced/actions" && actionRead) return actionRead;
      return { data: null, loading: !enabled, read: { value: enabled ? null : undefined } };
    },
    "components/UI.jsx": { ...ui, Media: ({ kind }) => kind === "player" ? React.createElement("span", { className: "player-avatar" }) : null },
    "components/PlanGate.jsx": { __esModule: true, LockMark: quiet, default: ({ children }) => access === "open" ? children : "locked" },
    "services/match-grades.js": { ...grades, useMatchGrades: () => ranking },
  });
  const page = openPage(t);
  const view = await page.mount(load("components/MatchBoard.jsx").default, { match, review: reviewShots(match), leaderPool: appearances.length ? appearances : match.leadingPlayers });
  return { view, page, ranking, calls, opened };
}
