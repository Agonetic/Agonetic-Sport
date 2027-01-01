import { prefetchActor } from "./navigation-prefetch.js";
import { cachedResource } from "./resources.js";

// The code of a match's, a player's and a club's page. Asked for from here (a shared module, so the root holds the only
// loader), a read ahead and the page itself fetch the same files: an `import()` written in two pages makes two copies.
export const loadMatchesPage = () => import("../views/MatchesPage.jsx");
import { codeOf } from "./part-code.js";
export const loadMatchDetail = codeOf(
  () => import("../components/MatchDetail.jsx"),
);
export const loadMatchPreview = codeOf(
  () => import("../components/MatchPreviewHeld.jsx"),
);

export const loadPlayersPage = () => import("../views/PlayersPage.jsx");
export const loadPlayerProfile = () =>
  import("../components/PlayerSeasonProfile.jsx");
export const loadClubsPage = () => import("../views/ClubsPage.jsx");
export const loadClubProfile = () =>
  import("../components/ClubScoutProfile.jsx");
/** What their first reads are made with. */
const loadPlayerReads = () => import("./player-prefetch.js");
const loadClubReads = () => import("./club-scout.js");
const loadCharts = () => import("../components/PlayerScoutCharts.jsx");

const together =
  (...loads) =>
  () =>
    Promise.all(loads.map((load) => load()));
/** Page -> its code in two steps: 36 to 83 KB, then 100 to 180 KB. */
const STEPS = {
  match: [loadMatchesPage, loadMatchDetail],
  player: [
    together(loadPlayerReads, loadClubReads),
    together(loadPlayersPage, loadPlayerProfile),
  ],
  club: [
    together(loadClubReads, loadCharts),
    together(loadClubsPage, loadClubProfile),
  ],
};

// A failed file is not an error here: the page asks for it again when it needs it, and reports it.
const ahead = (...loads) =>
  Promise.all(loads.map((load) => load().catch(() => {})));

/** A step that takes longer is on a slow network: the first takes 0.3 to 0.6 s at 1.6 Mb/s, 0.8 s and more on 3G. */
const SLOW_STEP_MS = 800;
/** The network was found slow: no other kind of page is read ahead in this visit. */
let slow = false;
/** Step -> how long it takes, asked once: a second rest, during it or later, knows the same time. */
const times = new Map();
const timed = async (load) => {
  const asked = performance.now();
  await ahead(load);
  return performance.now() - asked;
};

/**
 * What every page of a kind starts with, while the visitor is still looking through the list, in two steps. A step starts only while `calm()`, so that another page opened meanwhile does not wait behind both.
 * The first also tells how fast the network is, which Safari and Firefox do not say: on a slow one it is the last.
 * False if a step is left for a later rest.
 */
export async function readCodeAhead(kind, calm, steps = STEPS[kind]) {
  for (const load of steps) {
    if (slow) break;
    await new Promise((idle) =>
      (window.requestIdleCallback || setTimeout)(idle),
    );
    if (!calm()) return false;
    if (!times.has(load)) times.set(load, timed(load));
    const took = await times.get(load);
    if (load === steps[0] && took > SLOW_STEP_MS) slow = true;
  }
  return true;
}

/** The code of the match being opened, together with its data instead of after it. */
export const readOpenedMatchCode = (tab) =>
  ahead(
    loadMatchesPage,
    loadMatchDetail,
    ...(tab === "upcoming" ? [loadMatchPreview] : []),
  );

/** How long the reads of a page being opened are held for it: by then it has drawn, and holds them itself. */
const OPENING_MS = 10_000;

/**
 * A player's or a club's page being opened (`intent`: services/navigation-prefetch.js): its code, together with the
 * page's own request instead of after it, and the reads it made only once drawn, under the names it reads them by.
 * The large ones wait for the code: on a slow phone they would hold it back. `first`: the page opens on its first tab,
 * the only one these reads are for. Returns what lets them go, for a visitor who opens another page meanwhile.
 */
export function readOpenedActor(intent, first) {
  const { kind, manifest, params } = intent;
  const code = ahead(...STEPS[kind]);
  let gone = !first,
    release = () => {};
  const page = { manifest, season: params.season };
  const quiet = (work) => void work.catch(() => {});
  if (kind === "player") {
    quiet(
      loadPlayerReads().then(({ prefetchPlayerPage }) => {
        if (!gone) release = prefetchPlayerPage(page, params.player);
      }),
    );
    quiet(
      code.then(loadClubReads).then(({ startEuropeLevels }) => {
        if (!gone) startEuropeLevels(page);
      }),
    );
  } else {
    const controller = new AbortController();
    release = () => controller.abort();
    const club = prefetchActor(intent, { signal: controller.signal });
    quiet(
      Promise.all([code.then(loadClubReads), club]).then(
        ([{ startClubDossier }]) => {
          const data = cachedResource(intent.key);
          if (!gone && data)
            startClubDossier(params.team, { ...page, data }, { detail: false });
        },
      ),
    );
  }
  const letGo = () => {
    if (!release) return;
    gone = true;
    clearTimeout(timer);
    release();
    release = null;
  };
  const timer = setTimeout(letGo, OPENING_MS);
  return letGo;
}
