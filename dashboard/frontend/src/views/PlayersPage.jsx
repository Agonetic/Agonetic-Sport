"use client";
import "../players-pills.css";
import { useSearchParams } from "next/navigation";
import { useHydrated, useStaticQuery } from "../hooks/useStaticRender.js";
import { useEntryState } from "../hooks/useEntryState.js";
import { useAccess } from "../hooks/useAccess.js";
import React, {
  lazy,
  Suspense,
  useState,
  useMemo,
  useDeferredValue,
  useCallback,
  useEffect,
} from "react";
import Layout from "../components/Layout.jsx";
import {
  FootballContext,
  FootballDataContext,
  FootballFilterContext,
  useFootball,
  useFootballData,
  useFootballFilters,
} from "../hooks/FootballContext.jsx";
const LazyProfile = lazy(loadPlayerProfile);
import { PAGE_SIZE } from "../services/directory-report.js";
import PlayerWorkspace from "../components/PlayerWorkspace.jsx";
import PlayersSkeleton from "../components/PlayersSkeleton.jsx";
const PlayerMatchesPage = lazy(() => import("./PlayerMatchesPage.jsx"));
import { ResearchComparisonTray } from "../components/ResearchUI.jsx";
import PageFeedback from "../components/PageFeedback.jsx";
import useCompactRead from "../hooks/useCompactRead.js";
import useFantasySquads from "../hooks/useFantasySquads.js";
import {
  compactGeneration,
  compactQuery,
  playerReadParams,
} from "../services/compact-reads.js";
import {
  aggregateSeason,
  finishedAppearances,
  MIN_SEASON_MINUTES,
} from "../services/season-player.js";
import {
  PLAYER_RANKINGS,
  playerDirectoryRanking,
  playerDirectoryView,
  rankSeasonPlayers,
} from "../services/player-leaderboard.js";
import {
  playedEnough,
  playerAverage,
  playerDirectoryScope,
  searchPlayerAverages,
  sortPlayerAverages,
} from "../services/player-directory.js";
import { EMPTY_ADVANCED } from "../services/advanced-filters.js";
import { readDuel } from "../services/duel.js";
import { playerCohort } from "../services/player-cohort.js";
import { playerFirstKey } from "../services/player-resources.js";
import { useResourceBootstrap } from "../services/resource-bootstrap.js";
import { loadPlayerProfile } from "../services/page-code.js";
import usePreselect from "../hooks/usePreselect.js";
import { playersLeague } from "../services/preference-effects.js";
import { publicProfile } from "../services/public-half.js";
import { isOpenColumn } from "../services/scouting.js";
import { PUBLICATION_UNAVAILABLE } from "../services/publication-change.js";
import { useI18n } from "../i18n/I18nProvider.jsx";

const FIRST_PAGE = Object.freeze({ key: "", page: 1 });
const OTHER_PROFILE_VIEWS = [
  "stats",
  "scouting",
  "advanced",
  "games",
  "similar",
  "compare",
  "evolution",
  "physical",
  "projection",
  "matches",
];

// The directory and the in-app shell load a player's code when one is opened; his own page brings it (PlayerPage.jsx).
function DeferredProfile(props) {
  const { t } = useI18n();
  return (
    <Suspense
      fallback={<PlayersSkeleton player label={t("players.loadingProfile")} />}
    >
      <LazyProfile {...props} />
    </Suspense>
  );
}

/** His ranks as the page's HTML brought them (server/player-first.js), while they hold for what this visitor asks. */
function usePlayerFirst(id, season, comparisonKey) {
  const bootstrap = useResourceBootstrap();
  const hydrated = useHydrated();
  const key = playerFirstKey(season, id);
  const sent = bootstrap?.resources?.[key];
  const old = hydrated && Date.now() > bootstrap?.resourceUntil?.[key];
  return sent?.key === comparisonKey && !old ? sent : null;
}

/** `Transfer`: the tool « S'il signe là », from the page whose HTML already shows it. */
export default function PlayersPage({ Profile = DeferredProfile, Transfer }) {
  const { t } = useI18n();
  const params = useStaticQuery(useSearchParams());
  const profileView = params.get("playerView") || "overview";
  const f = useFootball(),
    fData = useFootballData(),
    fFilters = useFootballFilters(),
    [manualSort, setManualSort] = useEntryState("players:sort", null),
    [fantasyOnly, setFantasyOnly] = useState(false),
    fantasy = useFantasySquads() || {},
    activeFantasyFilter = Boolean(fantasyOnly && fantasy.hasFantasyPlayers),
    // Its page, with the publication it was read in: « back » finds the same rows, without a new read.
    [directoryPage, setDirectoryPage] = useEntryState(
      "players:page",
      FIRST_PAGE,
    ),
    [directoryFence, setDirectoryFence] = useState({ key: "", version: "" }),
    [comparisonIntent, setComparisonIntent] = useState(""),
    [cohortHints, setCohortHints] = useState({
      key: "",
      minTotalMinutes: MIN_SEASON_MINUTES,
      teams: null,
      waitingLevel: false,
    });
  const updateCohortHints = useCallback((next) => {
    setCohortHints((prev) => {
      const sameTeams =
        prev.teams === next.teams ||
        (Array.isArray(prev.teams) &&
          Array.isArray(next.teams) &&
          prev.teams.length === next.teams.length &&
          prev.teams.every((t, i) => t === next.teams[i]));
      if (
        prev.key === next.key &&
        prev.minTotalMinutes === next.minTotalMinutes &&
        prev.waitingLevel === next.waitingLevel &&
        prev.apart === next.apart &&
        sameTeams
      )
        return prev;
      return next;
    });
  }, []);
  const id = params.get("id") || f.entityId || null;
  // The profile's code starts with the page, not after his season's read (as ClubsPage.jsx).
  useEffect(() => {
    if (id && Profile === DeferredProfile)
      void loadPlayerProfile().catch(() => {});
  }, [id, Profile]);
  const duel = readDuel(params.get("duel"));
  // An address with players to compare opens « Comparer », alone he waits for the other (PL-3).
  const directoryView =
    duel.length >= 2
      ? "compare"
      : playerDirectoryView(
          params.get("playersView") || (duel.length && "compare"),
        );
  const comparing = !id && directoryView === "compare";
  // Effect 10: the league filter starts on the followed league when exactly one is followed.
  usePreselect("players", {
    ready: Boolean(
      f.preferencesReady && !id && !comparing && f.competitions?.length,
    ),
    candidate: playersLeague(f.preferences?.favoriteLeagueIds),
    inUrl: Boolean(params.get("league") || params.get("leagues")),
    options: new Set((f.competitions || []).map((c) => c.id)),
    current: f.filters.league,
    apply: (league) =>
      f.setFilters((v) => ({ ...v, league, leagues: [], match: "all" })),
  });
  const deferredFilters = useDeferredValue(f.filters);
  const filters = useMemo(
    () =>
      id
        ? {
            ...deferredFilters,
            minutes: 0,
            advanced: {
              ...EMPTY_ADVANCED,
              from: deferredFilters.advanced.from,
              to: deferredFilters.advanced.to,
            },
          }
        : deferredFilters,
    [id, deferredFilters],
  );

  const overview = Boolean(id && !OTHER_PROFILE_VIEWS.includes(profileView));
  // « Remplaçant » reads the directory's first page in Performances' order (its default
  // reference is the first player there).
  const ranking = playerDirectoryRanking(
    f.filters,
    !id && ["table", "replace"].includes(directoryView),
    f.compactMode,
  );
  const defaultSort = useMemo(
    () => ({ key: f.compactMode ? "score" : "grade", direction: "desc" }),
    [f.compactMode],
  );
  const everyFigure = useAccess("playerStats") === "open";
  // A column kept from a plan that has ended sorts nothing any more.
  const sort =
    PLAYER_RANKINGS[ranking]?.sort ||
    (isOpenColumn(manualSort?.key, everyFigure) && manualSort) ||
    defaultSort;
  const setSort = (next) => {
    setManualSort(next);
    if (ranking) f.setFilters((current) => ({ ...current, ranking: "all" }));
  };
  const mode = f.filters.basis;
  const setMode = (basis) => f.setFilters((v) => ({ ...v, basis }));
  // « Remplaçant » without a reference in the URL starts from the directory's first player: the
  // same first page Performances reads (cached when the visitor comes from it).
  const directoryRead =
    !id &&
    (directoryView === "table" ||
      // Its clubs' crests stand behind the two players.
      comparing ||
      (directoryView === "replace" && !params.get("replace")));
  const minimum =
    directoryView === "table" &&
    (!f.compactMode || f.manifest?.capabilities?.playerCohortFilters)
      ? f.filters.minTotalMinutes
      : 0;
  // « Remplaçant » shows no filter: none may choose its first player.
  const asked =
    directoryView === "replace"
      ? {
          ...f,
          filters: {
            ...f.filters,
            query: "",
            minutes: 0,
            match: "all",
            advanced: EMPTY_ADVANCED,
          },
        }
      : f;
  const pageFilters = playerReadParams(asked, {
    sort,
    ranking,
    limit: PAGE_SIZE,
    minTotalMinutes: minimum,
  });
  const queryKey = compactQuery({
      ...pageFilters,
      page: undefined,
      generation: undefined,
    }),
    requestedPage = directoryPage.key === queryKey ? directoryPage.page : 1,
    fence =
      directoryFence.key === queryKey ? directoryFence : directoryPage.fence,
    activeFence =
      fence?.key === queryKey && requestedPage !== fence.sourcePage
        ? fence.version
        : "",
    baseDirectoryParams = { ...pageFilters, page: requestedPage },
    directoryParams =
      !baseDirectoryParams.generation && activeFence
        ? { ...baseDirectoryParams, v: activeFence }
        : baseDirectoryParams,
    directory = useCompactRead("players", directoryParams, {
      enabled: f.compactMode && directoryRead && !activeFantasyFilter,
      refreshManifest: f.refreshManifest,
      clock: directoryParams.generation ? "" : compactGeneration(f.manifest),
    }),
    fantasyDirectoryParams = useMemo(() => {
      const leagueIds = fantasy.leagueIds || [];
      const teamIds = fantasy.teamIds || [];
      const publishedLeagues = new Set(
        f.manifest?.seasons
          ?.find((s) => s.id === f.season)
          ?.chunks?.map((c) => c.leagueId) || [],
      );
      const scopedLeagues = leagueIds.filter(
        (lid) => !publishedLeagues.size || publishedLeagues.has(lid),
      );
      if (
        fantasy.hasSingleLeagueLive &&
        scopedLeagues.length > 0 &&
        scopedLeagues.length === leagueIds.length
      ) {
        return {
          season: f.season,
          leagues: scopedLeagues.join(","),
          teams: teamIds.slice(0, 60).join(","),
          whole: 1,
          minutes: 0,
          basis: mode,
          sort: sort?.key || "score",
          direction: sort?.direction || "desc",
          page: 1,
          limit: 100,
        };
      }
      if (teamIds.length > 0) {
        return {
          season: f.season,
          leagues: "all",
          teams: teamIds.slice(0, 60).join(","),
          whole: 1,
          detail: "profile",
          minutes: 0,
          page: 1,
          limit: 100,
        };
      }
      return {
        season: f.season,
        leagues: scopedLeagues.length
          ? scopedLeagues.join(",")
          : baseDirectoryParams.leagues,
        whole: 1,
        detail: "profile",
        minutes: 0,
        page: 1,
        limit: 100,
      };
    }, [
      f.manifest,
      f.season,
      fantasy.hasSingleLeagueLive,
      fantasy.leagueIds,
      fantasy.teamIds,
      mode,
      sort?.key,
      sort?.direction,
      baseDirectoryParams.leagues,
    ]),
    fantasyDirectory = useCompactRead("players", fantasyDirectoryParams, {
      enabled: f.compactMode && directoryRead && activeFantasyFilter,
      refreshManifest: f.refreshManifest,
      clock: compactGeneration(f.manifest),
    });
  useEffect(() => {
    const version = directory.value?.meta?.version;
    if (baseDirectoryParams.generation) return;
    if (activeFence) {
      // Only a single page is rendered. If its predecessor's version expired,
      // retry this page once and pin subsequent navigation to the new version.
      if (
        directory.error === PUBLICATION_UNAVAILABLE ||
        directory.refreshError === PUBLICATION_UNAVAILABLE
      ) {
        setDirectoryFence({
          key: queryKey,
          version: "",
          sourcePage: requestedPage,
        });
      }
    } else if (version && !directory.error && !directory.refreshError) {
      setDirectoryFence({ key: queryKey, version, sourcePage: requestedPage });
    }
  }, [
    requestedPage,
    baseDirectoryParams.generation,
    directory.value?.meta?.version,
    directory.error,
    directory.refreshError,
    queryKey,
    activeFence,
  ]);
  const matchIndex = useMemo(
    () => new Map(f.data.matches.map((match) => [match.id, match])),
    [f.data.matches],
  );
  const contextRows = useMemo(
    () =>
      playerDirectoryScope(f.data.appearances, f.season, filters, matchIndex),
    [
      f.data.appearances,
      f.season,
      matchIndex,
      filters.league,
      filters.match,
      filters.advanced.role,
      filters.advanced.venue,
      filters.advanced.result,
      filters.advanced.from,
      filters.advanced.to,
      filters.leagues,
    ],
  );
  // The summaries count finished matches only; the match log (playerRows) keeps every
  // observation (VI-23 stage 5, FAILURE_MODES §14.2).
  const summaryRows = useMemo(
    () => finishedAppearances(f.data, contextRows),
    [f.data, contextRows],
  );
  // Without the plan that opens every figure, his season and his peers' hold the main ones (services/public-half.js).
  const subject = useMemo(() => {
    const season = id ? aggregateSeason(summaryRows, id) : null;
    return everyFigure ? season : publicProfile(season);
  }, [summaryRows, id, everyFigure]);
  const supportsCohortFilters =
    Boolean(id) && f.manifest?.capabilities?.playerCohortFilters === true;
  const subjectGroup = subject?.role?.group;
  const {
    params: cohortParams,
    eligible: radarEligible,
    key: comparisonKey,
  } = playerCohort(f, filters, { id, subject, overview, hints: cohortHints });
  const first = usePlayerFirst(id, f.season, comparisonKey);
  const requestComparisons = useCallback(
    () => setComparisonIntent(comparisonKey),
    [comparisonKey],
  );
  const expectedHintsKey = `${id || ""}:${f.season}:${overview ? "overview" : profileView}`;
  const waitingForLevelTeams =
    supportsCohortFilters &&
    (cohortHints.key !== expectedHintsKey || cohortHints.waitingLevel);
  // Similar profiles are worked out here, from the cohort: locked, it is not read.
  const similarLocked =
      useAccess("similar") !== "open" && profileView === "similar",
    // So are these tabs: locked, nobody is compared.
    fitLocked = useAccess("fit") !== "open" && profileView === "projection",
    viewLocked =
      similarLocked ||
      fitLocked ||
      (!everyFigure &&
        ["analysis", "scouting", "advanced"].includes(profileView));
  const needsCohort =
    f.compactMode &&
    !viewLocked &&
    !waitingForLevelTeams &&
    (id
      ? Boolean(subjectGroup) &&
        ([
          "similar",
          "compare",
          "advanced",
          "scouting",
          "evolution",
          "games",
          "physical",
          "projection",
        ].includes(profileView) ||
          (((overview && radarEligible) || profileView === "stats") &&
            comparisonIntent === comparisonKey))
      : false);
  // Tabs built on the cohort; elsewhere it only feeds the rail's Agonetic index.
  const cohortTab = ["similar", "compare", "advanced", "stats"].includes(
    profileView,
  );
  const cohort = useCompactRead("players", cohortParams, {
    enabled: needsCohort,
    allPages: true,
    // Profile cohorts (and the all-positions comparison) read a bounded
    // pair of pages at a time.
    parallelPages: true,
    refreshManifest: f.refreshManifest,
    // A cohort that names no publication is asked again at each new one: the API
    // answers that it is unchanged, or gives the new one.
    clock: cohortParams.generation ? "" : compactGeneration(f.manifest),
  });
  const profiles = useMemo(
    () =>
      cohort.value?.data.players.map((row) =>
        everyFigure ? row.profile : publicProfile(row.profile),
      ) || [],
    [cohort.value, everyFigure],
  );
  const directoryRows = useMemo(() => {
    if (f.compactMode && directoryRead && activeFantasyFilter) {
      const raw = fantasyDirectory.value?.data.players || [];
      const rows =
        fantasyDirectoryParams.detail === "profile"
          ? raw
              .filter((row) => fantasy.playerIds.has(row.id || row.playerId))
              .map((row) => playerAverage(row.profile, mode))
          : raw
              .filter((row) => fantasy.playerIds.has(row.playerId || row.id))
              .map((row) => ({
                ...row,
                score: row.power?.score ?? null,
              }));
      const searched = searchPlayerAverages(rows, filters.query);
      return ranking
        ? rankSeasonPlayers(searched, ranking)
        : sortPlayerAverages(searched, sort);
    }
    if (f.compactMode && directoryRead) {
      return (directory.value?.data.players || []).map((row) => ({
        ...row,
        score: row.power?.score ?? null,
      }));
    }
    return [];
  }, [
    filters.query,
    sort,
    ranking,
    mode,
    f.compactMode,
    directoryRead,
    directory.value,
    activeFantasyFilter,
    fantasyDirectory.value,
    fantasyDirectoryParams.detail,
    fantasy.playerIds,
  ]);
  const visibleDirectory = useMemo(
    () =>
      minimum && (!f.compactMode || activeFantasyFilter)
        ? directoryRows.filter((row) =>
            playedEnough(row.profile, minimum, sort, mode),
          )
        : directoryRows,
    [minimum, f.compactMode, activeFantasyFilter, directoryRows, sort, mode],
  );
  const playerRows = useMemo(() => {
    if (!id) return [];
    return contextRows.filter((row) => row.playerId === id);
  }, [id, contextRows]);
  const mergedTeams = useMemo(() => {
    return [
      ...new Map(
        [
          ...(fData.data.teams || []),
          ...(directory.value?.data.teams || []),
          ...(fantasyDirectory.value?.data.teams || []),
          ...(cohort.value?.data.teams || []),
        ].map((team) => [team.id, team]),
      ).values(),
    ];
  }, [fData.data.teams, directory.value, fantasyDirectory.value, cohort.value]);
  const displayDataContext = useMemo(
    () =>
      Object.assign(Object.create(fData), {
        data: { ...fData.data, teams: mergedTeams },
      }),
    [fData, mergedTeams],
  );
  const displayFilterContext = useMemo(
    () => (id ? Object.assign(Object.create(fFilters), { filters }) : fFilters),
    [fFilters, id, filters],
  );
  const displayContext = useMemo(() => {
    const profileFilters = id ? { filters } : {};
    return Object.assign(Object.create(f), {
      ...profileFilters,
      data: { ...f.data, teams: mergedTeams },
    });
  }, [f, id, filters, mergedTeams]);
  // Preserve old profile links while the dedicated route owns new match lists.
  if (id && profileView === "matches")
    return (
      <Suspense fallback={<PlayersSkeleton player />}>
        <PlayerMatchesPage currentRows={aggregateSeason(playerRows, id).rows} />
      </Suspense>
    );
  return (
    <FootballDataContext.Provider value={displayDataContext}>
      <FootballFilterContext.Provider value={displayFilterContext}>
        <FootballContext.Provider value={displayContext}>
          <Layout
            path="/joueurs/"
            hideHeading
            className={
              id ? "players-page player-page" : "players-page directory-page"
            }
            loader={<PlayersSkeleton player={Boolean(id)} />}
            performanceComparison={Boolean(id)}
          >
            {id && !overview && cohortTab && needsCohort && cohort.loading && (
              // Said, not drawn: the tab shows its own wait, and two grey lines here pushed the whole page down and up again.
              <p className="sr-only" role="status">
                {t("players.loadingComparisons")}
              </p>
            )}
            {id && !overview && needsCohort && cohort.error && (
              <p role="alert" className="notice notice-warning">
                {t("players.comparisonsUnavailable")} {cohort.error}{" "}
                <button onClick={cohort.retry}>{t("errors.retry")}</button>
              </p>
            )}
            {id && (
              <Profile
                id={id}
                backHref={f.href("/joueurs/", { id: "", q: "" })}
                rows={playerRows}
                summaryProfile={subject}
                scopeRows={summaryRows}
                profiles={profiles}
                comparisonsReady={
                  (overview && !radarEligible) ||
                  // null: they failed, as said above.
                  (cohort.error ? null : Boolean(cohort.value))
                }
                first={first}
                onNeedComparisons={requestComparisons}
                onCohortHints={updateCohortHints}
                radarComparison={
                  overview && f.compactMode && radarEligible ? cohort : null
                }
              />
            )}
            {!id && (
              <PlayerWorkspace
                view={directoryView}
                Transfer={Transfer}
                duel={duel}
                summaryRows={summaryRows}
                minimum={minimum}
                rows={visibleDirectory}
                sort={sort}
                onSort={setSort}
                ranking={ranking}
                onRanking={(value) =>
                  f.setFilters((current) => ({
                    ...current,
                    ranking: value || "all",
                    basis: value && value !== "grade" ? "total" : current.basis,
                  }))
                }
                mode={mode}
                onMode={setMode}
                fantasyOnly={activeFantasyFilter}
                onFantasyOnly={setFantasyOnly}
                pagination={
                  f.compactMode && !activeFantasyFilter
                    ? directory.value?.pagination
                    : undefined
                }
                onPage={
                  f.compactMode && !activeFantasyFilter
                    ? (value) =>
                        setDirectoryPage({ key: queryKey, page: value, fence })
                    : undefined
                }
                resource={
                  directoryView === "table"
                    ? activeFantasyFilter
                      ? fantasyDirectory
                      : directory
                    : null
                }
              />
            )}
            {id && (
              <PageFeedback
                entityType="player"
                entityName={subject?.name || playerRows[0]?.name || ""}
                entityId={id}
                fallbackPath="/joueurs"
              />
            )}
            {!comparing &&
              (id || directoryView !== "table" || directory.error) && (
                <ResearchComparisonTray performanceComparison={Boolean(id)} />
              )}
          </Layout>
        </FootballContext.Provider>
      </FootballFilterContext.Provider>
    </FootballDataContext.Provider>
  );
}
