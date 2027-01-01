"use client";
// Only the selected fixture reads season history, using the match page's
// shared navigation cache. All rows reuse the paged week and live feed.
import "../calendar.css";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import {
  useStaticHydration,
  useStaticQuery,
  useStaticRender,
} from "../hooks/useStaticRender.js";
import React, {
  lazy,
  memo,
  Suspense,
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import { useFootball } from "../hooks/FootballContext.jsx";
import useFavourites from "../hooks/useFavourites.js";
import useFantasySquads from "../hooks/useFantasySquads.js";
import { FixtureFantasyBadges } from "./FantasyBadge.jsx";
import useLiveScores from "../hooks/useLiveScores.js";
import { LiveFirstPlace, LiveFirstScript } from "./LiveFirst.jsx";
import { FINAL_SPAN_MS } from "../services/live-first.js";
import { recordPreselectionChange } from "../hooks/usePreselect.js";
import { isFeedStale, liveTickState } from "../services/match-live.js";
import { ctmcReader } from "../../../shared/inplay.js";
import { liveForecast, shareTriplet } from "../services/forecasts.js";
import { useResource } from "../services/resources.js";
import {
  competitionIndex,
  fixtureCompetition,
} from "../services/competition-identity.js";
import { orderedCompetitions } from "../services/competition-selector.js";
import { involvesFavourite } from "../services/preference-effects.js";
import { parisDay, shiftDay } from "../services/fixtures.js";
import {
  formatClock,
  formatLocalizedDate,
  useVisitorTimeZone,
} from "../i18n/formatters.js";
import {
  byDay,
  calendarPlace,
  coveredDay,
  dayInSentence,
  dayTitle,
  fixtureState,
  groupByCompetition,
  PROVISIONAL_SPAN_MS,
  readWeek,
  seasonAfter,
  seasonBounds,
  sharedRound,
  weekFilters,
  weekTitle,
  DAY_PAGES,
} from "../services/calendar-week.js";
import Icon from "./Icon.jsx";
import { Media } from "./UI.jsx";
import { matchForecast } from "../services/cup-matches.js";
import { clubLabel } from "./HomeCommon.jsx";
import CalendarCentre, {
  CalendarBadge,
  ForecastTrack,
} from "./CalendarCentre.jsx";
import SamePageLink from "./SamePageLink.jsx";
import SeasonSelect from "./SeasonSelect.jsx";
import { CompetitionPicker, EUROPE_SCOPE } from "./CompetitionPicker.jsx";
import { ResearchLists } from "./ResearchUI.jsx";
import { CalendarBodySkeleton } from "./CalendarSkeleton.jsx";
import { useI18n } from "../i18n/I18nProvider.jsx";
import { pluralKey } from "../i18n/engine.js";
import { localizeCountry } from "../i18n/countries.js";

// The forecasts, chances and stakes of the day: its code and reads load on demand.
const DayAnalysis = lazy(() => import("./DayAnalysis.jsx"));
const ForecastRecord = lazy(() => import("./tools/ForecastRecord.jsx"));
const LIVE_LEAD_MS = 30 * 60_000;
// The states whose score the page's inline script may write before its code (LiveFirst.jsx).
const AWAITS_SCORE = new Set(["upcoming", "live", "stale"]);
const MAX_TIMEOUT_MS = 2_147_483_647;
function nextParisMidnightMs(now) {
  const cur = parisDay(now);
  let lo = now;
  let hi = now + 26 * 3_600_000;
  while (parisDay(hi) === cur) hi += 3_600_000;
  while (hi - lo > 1000) {
    const mid = Math.floor((lo + hi) / 2);
    if (parisDay(mid) === cur) lo = mid;
    else hi = mid;
  }
  return hi + 1000;
}
// Keep the day and the matches to follow current even while hidden. Otherwise
// the live feed starts again with the old subscriptions when the tab returns.
function clockBoundary(entries, now, next) {
  if (next < now || parisDay(now) !== parisDay(next)) return true;
  return entries.some(({ fixture, kickoff }) => {
    const state = fixtureState(fixture, kickoff, now);
    if (state !== fixtureState(fixture, kickoff, next)) return true;
    return (
      state === "stale" &&
      now - kickoff <= PROVISIONAL_SPAN_MS &&
      next - kickoff > PROVISIONAL_SPAN_MS
    );
  });
}

function useClock(active, wakeAt, entries) {
  // A static page's HTML shows the days and the matches' states at the time it was made: hydrate with that
  // time, then take the real one at once (GH #439).
  const staticRender = useStaticRender();
  const serverTime = useStaticHydration() ? staticRender.renderedAt : null;
  const [{ now }, setTime] = useState(() => ({
    now: serverTime ?? Date.now(),
  }));
  const fromServer = useRef(serverTime != null);
  const lastTick = useRef(now);
  // A single timer per calendar. Minute readers can catch up without rerunning
  // the week, its subscriptions, club links, or the badges on every row.
  const [clock] = useState(() => {
    const listeners = new Set();
    return {
      sample: null,
      boundary: null,
      subscribe(listener) {
        listeners.add(listener);
        return () => listeners.delete(listener);
      },
      tick() {
        listeners.forEach((listener) => listener());
      },
    };
  });
  useEffect(() => {
    if (!fromServer.current) return;
    fromServer.current = false;
    lastTick.current = Date.now();
    setTime({ now: lastTick.current });
  }, []);
  // A new week can finish loading in the background. Give that render the
  // latest sample without making every hidden tick draw the calendar.
  const subscribe = useCallback(
    (notify) => {
      const update = () => {
        const previous = lastTick.current;
        const next = Date.now();
        lastTick.current = next;
        const hidden = document.visibilityState === "hidden";
        if (active) {
          clock.sample = next;
          // A kick-off or change of date also affects the list while hidden.
          if (clockBoundary(entries.current, previous, next)) {
            clock.boundary = { now: next };
            notify();
          }
          // A clock correction can return to the exact timestamp a memoized
          // row already has, while its minute has moved on in the meantime.
          if (!hidden) clock.tick();
          return;
        }
        clock.boundary = clock.sample = null;
        setTime({ now: next });
      };
      const timer = active ? window.setInterval(update, 30_000) : null;
      const delay =
        !active && wakeAt != null ? Math.max(0, wakeAt - Date.now()) : null;
      const wakeTimer =
        delay != null && delay <= MAX_TIMEOUT_MS
          ? window.setTimeout(update, delay)
          : null;
      document.addEventListener("visibilitychange", update);
      return () => {
        if (timer != null) window.clearInterval(timer);
        if (wakeTimer != null) window.clearTimeout(wakeTimer);
        document.removeEventListener("visibilitychange", update);
      };
    },
    [active, wakeAt, entries, clock],
  );
  const boundary = useSyncExternalStore(
    subscribe,
    () => clock.boundary,
    () => null,
  );
  return [boundary?.now ?? now, clock];
}

// The whole row depends on the score's tone and whether its time link
// describes a forecast. Only the changing contents need intermediate ticks.
const idle = () => () => {};
function useMatchTime(clock, now, running, live, prediction) {
  const read = () => clock.sample ?? now;
  useSyncExternalStore(
    now != null && (running || live) ? clock.subscribe : idle,
    running
      ? read
      : () => {
          const time = read();
          const stale = isFeedStale(live, time);
          return prediction?.(time) ? (stale ? "stale" : "live") : stale;
        },
    () => null,
  );
  return read();
}

function LiveMinute({ clock, now, live }) {
  const { t } = useI18n();
  const time = useMatchTime(clock, now, true);
  return (
    <span className="calendar-live-clock">
      {liveTickState(live, { isLive: true, t, now: time }).clock ||
        t("common.live")}
    </span>
  );
}

function CalendarBar() {
  const f = useFootball();
  const { t } = useI18n();
  const competitions = useMemo(
    () => orderedCompetitions(f.allCompetitions || f.competitions),
    [f.allCompetitions, f.competitions],
  );
  return (
    <div
      className="home-settings calendar-bar"
      role="group"
      aria-label={t("calendar.settingsAria")}
    >
      <SeasonSelect
        bare
        controlId="season-filter"
        value={f.season}
        seasons={f.manifest.seasons.map((season) => season.id)}
        onChange={(season) => {
          if (season === f.season) return;
          f.changeSeason(season);
          // Another season opens on its own days, not on the day left in the address.
          const url = new URL(window.location.href);
          url.searchParams.delete("day");
          url.searchParams.delete("week");
          window.history.replaceState(
            null,
            "",
            url.pathname + url.search + url.hash,
          );
        }}
      />
      <CompetitionPicker
        bare
        controlId="league-filter"
        searchable={false}
        competitions={competitions}
        value={
          f.filters.league === "all" && f.focus === "europe"
            ? EUROPE_SCOPE
            : f.filters.league
        }
        topEurope
        onChange={(value) => {
          const preset = value === "all" || value === EUROPE_SCOPE;
          const focus = value === EUROPE_SCOPE ? "europe" : "all";
          const league = preset ? "all" : value;
          // A scope change can remount the view before its preselection effect observes the clear.
          recordPreselectionChange("matches", league);
          if (
            preset
              ? f.focus !== focus
              : !f.competitions.some((competition) => competition.id === value)
          )
            f.changeFocus(focus);
          f.setFilters((v) => ({ ...v, league, leagues: [], match: "all" }));
        }}
      />
    </div>
  );
}

const OFF_KEYS = {
  awarded: "calendar.awarded",
  postponed: "calendar.postponed",
  canceled: "calendar.canceled",
  abandoned: "calendar.abandoned",
  suspended: "calendar.suspended",
};

// The row and its probability bar share one calculation per clock sample.
// Keep the snapshot stable while React checks the same time more than once.
function livePrediction(fixture, live, model) {
  if (!fixture.forecast || !live) return null;
  // Only a mounted row retains its table, and only for this fixture,
  // observation and model. A different score or dismissal starts afresh.
  const read = ctmcReader(fixture.rates?.home, fixture.rates?.away, model, {
    singleScore: true,
  });
  let sample, result;
  return (now) => {
    if (now !== sample) {
      const value = liveForecast(fixture.forecast, fixture.rates, live, model, {
        now,
        read,
      });
      // Never show static pre-match probabilities alongside a live score.
      result = value?.isLive ? matchForecast(value) : null;
      sample = now;
    }
    return result;
  };
}

function fixtureView(
  entry,
  now,
  liveData,
  f,
  t,
  locale,
  timeZone,
  prediction = livePrediction(entry.fixture, liveData, f.manifest?.inplayModel),
) {
  const { fixture, kickoff, day } = entry;
  const state = fixtureState(fixture, kickoff, now);
  const home = fixture.home_team || {},
    away = fixture.away_team || {};
  const hour =
    kickoff === null
      ? t("calendar.tbd")
      : formatClock(kickoff, locale, timeZone);
  // GH #409 (BH-01): past KO + 4.5h (`state === "stale"`), retain finished/abandoned provisional results from /live/scores.
  const provisionalPast =
    state === "stale" &&
    Boolean(
      liveData &&
      (liveData.status === "finished" || liveData.status === "abandoned"),
    );
  // GH #409 (Fable #3): never demote a match that core already marks in_play back to upcoming.
  const liveScheduled =
    state === "live" &&
    fixture.status !== "in_play" &&
    liveData?.status === "scheduled";
  const liveForSuspended =
    state === "suspended" &&
    Boolean(liveData && liveData.status !== "scheduled");
  const tick =
    (state === "live" && !liveScheduled) || provisionalPast || liveForSuspended
      ? liveTickState(liveData, { isLive: true, kickoffText: hour, t, now })
      : null;
  const liveOver = Boolean(tick?.isOver);
  const liveAbandoned =
    tick?.tone === "over" && liveData?.status === "abandoned";
  const sh = liveOver && tick.scores ? tick.scores[0] : fixture.score_home,
    sa = liveOver && tick.scores ? tick.scores[1] : fixture.score_away,
    ph = tick?.penalties ? tick.penalties[0] : fixture.score_penalty_home,
    pa = tick?.penalties ? tick.penalties[1] : fixture.score_penalty_away;
  const complete = Number.isFinite(sh) && Number.isFinite(sa);
  const scored = (state === "over" || liveOver) && complete;
  const stoppedScore =
    !tick &&
    (state === "suspended" || fixture.status === "awarded") &&
    complete;
  const livePenalties = Boolean(
    tick?.penalties && tick?.scores && tick.scores[0] === tick.scores[1],
  );
  const penalties =
    (scored && sh === sa && Number.isFinite(ph) && Number.isFinite(pa)) ||
    livePenalties;
  const penText = penalties
    ? t("calendar.penalties", { home: ph, away: pa })
    : undefined;
  const rowState = liveAbandoned
    ? "off"
    : liveOver
      ? "over"
      : liveForSuspended
        ? "live"
        : liveScheduled
          ? "upcoming"
          : state;
  const forecast =
    rowState === "live"
      ? (prediction?.(now) ?? null)
      : rowState === "upcoming"
        ? matchForecast(fixture.forecast)
        : null;
  const shares =
    forecast &&
    shareTriplet(
      forecast.home,
      forecast.draw,
      forecast.away,
      rowState === "live" || fixture.forecast?.isLive,
    );
  const scores =
    scored || stoppedScore
      ? [sh, sa]
      : rowState === "live"
        ? tick?.scores
        : null;
  const status =
    scored && !liveAbandoned
      ? t("calendar.ft")
      : rowState === "live" || liveAbandoned
        ? tick?.clock || t("common.live")
        : OFF_KEYS[fixture.status]
          ? t(OFF_KEYS[fixture.status])
          : null;
  const href = f.href("/matchs/", {
    id: fixture.id,
    competition: fixture.league?.id || "",
    sourceSeason: fixture.season || "",
    from: "calendar",
    day,
  });
  return {
    fixture,
    home,
    away,
    hour,
    kickoff,
    day,
    href,
    rowState,
    liveData,
    tick,
    status,
    penText,
    scores,
    shares,
    forecast,
  };
}

function ProbabilityBar({ view, id, clock, now, prediction }) {
  const { t } = useI18n();
  const { home, away } = view;
  const forecast = useSyncExternalStore(
    prediction ? clock.subscribe : idle,
    () => (prediction ? prediction(clock.sample ?? now) : view.forecast),
    () => view.forecast,
  );
  if (!forecast) return null;
  const shares =
    forecast === view.forecast
      ? view.shares
      : shareTriplet(forecast.home, forecast.draw, forecast.away, true);
  const labels = [
    home.name || t("filters.venue.home"),
    t("filters.result.draw"),
    away.name || t("filters.venue.away"),
  ];
  const sides = ["home", "draw", "away"];
  const description = sides
    .map((side, i) => `${labels[i]} ${shares[side]}`)
    .join(" · ");
  return (
    <span
      id={id}
      className="calendar-probability"
      title={description}
      role="img"
      aria-label={description}
    >
      <span className="calendar-shares">
        {sides.map((side) => (
          <span key={side} data-share={side}>
            {shares[side]}
          </span>
        ))}
      </span>
      <ForecastTrack forecast={forecast} />
    </span>
  );
}

/**
 * The places of a score written before the page's code (LiveFirst.jsx), above what the row says meanwhile: the page is
 * kept, and since it was drawn the match may have started (`mayStart`) or ended. They stay until the row has the score.
 */
function EarlyScore({ id, mayStart }) {
  const { t } = useI18n();
  const goals = (side) => (
    <LiveFirstPlace
      id={id}
      side={side}
      when="final provisional"
      data-side={side}
    />
  );
  return (
    <>
      {mayStart && (
        <LiveFirstPlace
          className="calendar-mid calendar-live"
          id={id}
          data-tone="live"
        >
          <i aria-hidden="true" />
          <LiveFirstPlace className="calendar-live-score" id={id} side="both" />
          <span className="calendar-live-clock">{t("common.live")}</span>
        </LiveFirstPlace>
      )}
      <LiveFirstPlace
        className="calendar-mid calendar-scoreline"
        id={id}
        when="final provisional"
      >
        <strong>
          {goals("home")} – {goals("away")}
        </strong>
        <span>{t("calendar.ft")}</span>
      </LiveFirstPlace>
    </>
  );
}

/** Its props are all that a row reads from the list: a live message changes `live` for one match, and only that row is
 * drawn again. A routine clock tick updates the time and probabilities separately. */
const Row = memo(function Row({
  entry,
  now,
  clock,
  timeZone,
  live,
  selected,
  onSelect,
  deferImages,
  favourite,
  badgesForFixture,
  playerIds,
}) {
  const f = useFootball();
  const { locale, t } = useI18n();
  const model = f.manifest?.inplayModel;
  const prediction = useMemo(
    () => livePrediction(entry.fixture, live, model),
    [entry.fixture, live, model],
  );
  const time = useMatchTime(clock, now, false, live, prediction);
  const view = fixtureView(
    entry,
    time,
    live,
    f,
    t,
    locale,
    timeZone,
    prediction,
  );
  const {
    fixture,
    home,
    away,
    hour,
    kickoff,
    href,
    rowState,
    liveData,
    tick,
    status,
    penText,
    scores,
    shares,
  } = view;
  const [drawnAs] = useState(rowState);
  const id = useId();
  const team = (info, side) => (
    <span className="calendar-team" title={info.name}>
      <CalendarBadge team={info} season={fixture.season} defer={deferImages} />
      <span
        className="calendar-team-name"
        id={`${id}-${side}`}
        data-club-side={side}
      >
        {clubLabel(info.name) || t("calendar.teamTbd")}
      </span>
    </span>
  );
  return (
    <div
      className={`calendar-row${favourite ? " is-favourite" : ""}`}
      data-state={rowState}
      data-fixture-id={fixture.id}
      data-live-tone={rowState === "live" ? tick?.tone || undefined : undefined}
      aria-current={selected ? "true" : undefined}
    >
      {/* The time link covers the row. Each crest sits above it as a separate link. */}
      <Link
        className="calendar-time calendar-match-action"
        id={`${id}-time`}
        aria-labelledby={`${id}-time ${id}-home ${id}-outcome ${id}-away`}
        aria-describedby={shares ? `${id}-forecast` : undefined}
        aria-expanded={selected}
        aria-controls={selected ? "calendar-centre" : undefined}
        role="button"
        onKeyDown={(event) => {
          if (event.key === " ") {
            event.preventDefault();
            if (!event.repeat) onSelect(fixture.id, selected);
          }
        }}
        href={href}
        prefetch={false}
        onClick={(event) => {
          if (
            event.metaKey ||
            event.ctrlKey ||
            event.shiftKey ||
            event.altKey ||
            event.button !== 0
          )
            return;
          event.preventDefault();
          onSelect(fixture.id, selected);
        }}
      >
        {kickoff === null ? (
          hour
        ) : (
          <time dateTime={new Date(kickoff).toISOString()}>{hour}</time>
        )}
      </Link>
      <span className="calendar-pair">
        {team(home, "home")}
        <span className="calendar-outcome" id={`${id}-outcome`}>
          {!scores && kickoff !== null && AWAITS_SCORE.has(rowState) && (
            <EarlyScore id={fixture.id} mayStart={drawnAs !== "live"} />
          )}
          {rowState === "live" ? (
            <strong
              className="calendar-mid calendar-live"
              data-state="live"
              data-tone={tick?.tone}
            >
              {tick?.showDot && <i aria-hidden="true" />}
              {scores ? (
                <span className="calendar-live-score">
                  {scores.join(" – ")}
                </span>
              ) : (
                <LiveFirstPlace
                  className="calendar-live-score"
                  id={fixture.id}
                  side="both"
                />
              )}
              <LiveMinute clock={clock} now={now} live={live} />
            </strong>
          ) : scores ? (
            <span
              className="calendar-mid calendar-scoreline"
              data-state={rowState}
            >
              <strong>
                <span data-side="home">{scores[0]}</span> –{" "}
                <span data-side="away">{scores[1]}</span>
              </strong>
              <span>{status}</span>
            </span>
          ) : (
            <span className="calendar-mid" data-state={rowState}>
              {status || "–"}
            </span>
          )}
          {penText && <small>{penText}</small>}
        </span>
        {team(away, "away")}
        {shares && (
          <ProbabilityBar
            id={`${id}-forecast`}
            view={view}
            now={now}
            clock={clock}
            prediction={rowState === "live" ? prediction : null}
          />
        )}
      </span>
      <Icon className="calendar-open" name={selected ? "close" : "right"} />
      <FixtureFantasyBadges
        badges={badgesForFixture(home.id, away.id)}
        liveData={liveData}
        playerIds={playerIds}
      />
    </div>
  );
});

// A competition stays collapsed across dates and screen sizes in this tab.
const FOLDED_KEY = "vega:calendar-folded";
const NONE_FOLDED = new Set();
const foldListeners = new Set();
let folded = null;
function readFolded() {
  if (folded) return folded;
  let ids = [];
  try {
    ids = JSON.parse(window.sessionStorage.getItem(FOLDED_KEY) || "[]");
  } catch {
    ids = [];
  }
  folded = new Set(
    Array.isArray(ids) ? ids.filter((id) => typeof id === "string") : [],
  );
  return folded;
}
function subscribeFolded(listener) {
  foldListeners.add(listener);
  return () => foldListeners.delete(listener);
}
function toggleFolded(id) {
  const next = new Set(readFolded());
  if (next.has(id)) next.delete(id);
  else next.add(id);
  folded = next;
  try {
    window.sessionStorage.setItem(FOLDED_KEY, JSON.stringify([...next]));
  } catch {
    // Private mode: folded for this page only.
  }
  foldListeners.forEach((listener) => listener());
}

function DayCard({
  entries,
  clock,
  now,
  day,
  fantasy,
  liveScores = null,
  isEntryLive = null,
}) {
  const f = useFootball(),
    { lang, locale, t } = useI18n(),
    timeZone = useVisitorTimeZone(),
    favouriteClubs = useFavourites().clubs;
  const foldedIds = useSyncExternalStore(
    subscribeFolded,
    readFolded,
    () => NONE_FOLDED,
  );
  const uid = useId();
  const index = useMemo(
    () => competitionIndex(f.competitions, f.data?.competitions, f.catalog),
    [f.competitions, f.data?.competitions, f.catalog],
  );
  const followed = useMemo(
    () => new Set(f.preferences?.favoriteLeagueIds || []),
    [f.preferences?.favoriteLeagueIds],
  );
  const favourite = (fixture) => involvesFavourite(fixture, favouriteClubs);
  const groups = useMemo(
    () =>
      groupByCompetition(
        // Break simultaneous kickoffs by the displayed home club.
        [...entries].sort(
          (a, b) =>
            (a.kickoff ?? Infinity) - (b.kickoff ?? Infinity) ||
            clubLabel(a.fixture.home_team?.name).localeCompare(
              clubLabel(b.fixture.home_team?.name),
              locale,
            ),
        ),
        {
          followed,
          favourite: (fixture) => involvesFavourite(fixture, favouriteClubs),
          hasLive: isEntryLive || undefined,
          name: (id) => index.get(id)?.name || id,
        },
      ),
    [entries, followed, favouriteClubs, isEntryLive, index, locale],
  );
  const [picked, setPicked] = useState(null);
  const listRef = useRef(null);
  const close = useCallback(() => {
    const row = listRef.current?.querySelector(
      '.calendar-row[aria-current="true"] .calendar-match-action',
    );
    setPicked(null);
    row?.focus({ preventScroll: true });
  }, []);
  const select = useCallback(
    (id, open) => (open ? close() : setPicked(id)),
    [close],
  );
  // Clear a filtered-out selection so removing a filter cannot reopen it.
  useEffect(() => {
    if (picked && !entries.some((entry) => entry.fixture.id === picked))
      setPicked(null);
  }, [entries, picked]);
  const zones = useMemo(() => {
    const formatter = new Intl.DateTimeFormat("en-GB", {
      timeZone,
      timeZoneName: "short",
    });
    const names = new Map();
    for (const { kickoff } of entries)
      if (kickoff != null && !names.has(kickoff))
        names.set(
          kickoff,
          formatter
            .formatToParts(kickoff)
            .find((part) => part.type === "timeZoneName")?.value,
        );
    return names;
  }, [entries, timeZone]);
  const open = entries.find(({ fixture }) => fixture.id === picked);
  const time = useMatchTime(clock, now, open);
  const selected =
    open &&
    fixtureView(open, time, liveScores?.[picked], f, t, locale, timeZone);
  let firstRow = 0;
  return (
    <>
      <section
        className="calendar-card"
        ref={listRef}
        aria-label={t("calendar.matchesOfDayAria", {
          day: dayInSentence(day, lang),
        })}
      >
        {groups.map(({ id, entries: list }, position) => {
          const start = firstRow;
          firstRow += list.length;
          const competition = fixtureCompetition(list[0].fixture, index),
            round = sharedRound(list),
            offsets = new Set(
              list.map((entry) => zones.get(entry.kickoff)).filter(Boolean),
            ),
            zone = offsets.size === 1 ? [...offsets][0] : null,
            isFolded = foldedIds.has(id),
            rowsId = `${uid}-rows-${position}`;
          return (
            <div
              className="calendar-group"
              key={id}
              data-league={id}
              data-folded={isFolded ? "" : undefined}
              aria-label={competition.name}
            >
              <header className="calendar-group-head">
                <button
                  type="button"
                  className="calendar-group-fold"
                  aria-expanded={!isFolded}
                  aria-controls={rowsId}
                  aria-label={`${competition.name}, ${t(pluralKey("common.match", list.length), { count: list.length })}`}
                  onClick={() => {
                    if (
                      !isFolded &&
                      picked &&
                      list.some(({ fixture }) => fixture.id === picked)
                    )
                      setPicked(null);
                    toggleFolded(id);
                  }}
                >
                  <Media
                    name={competition.name}
                    url={competition.imageUrl}
                    defer={start >= 10}
                    className="crest calendar-group-logo"
                  />
                  <span className="calendar-group-name">
                    {competition.name}
                  </span>
                  <Icon name="chevron" className="calendar-group-caret" />
                  {isFolded && (
                    <span className="calendar-group-count">{list.length}</span>
                  )}
                  <span
                    className="calendar-group-meta"
                    title={localizeCountry(competition.country, lang)}
                  >
                    {round
                      ? t("common.matchdayShort", { day: round })
                      : localizeCountry(competition.country, lang)}
                    {zone && (
                      <span title={timeZone}>
                        {round || competition.country ? " · " : ""}
                        {zone}
                      </span>
                    )}
                  </span>
                </button>
                {competition.id && (
                  <Link
                    prefetch={false}
                    className="calendar-group-open"
                    href={f.href("/competitions/", { id: competition.id })}
                    aria-label={t("calendar.openCompetition", {
                      name: competition.name,
                    })}
                  >
                    <Icon name="external" />
                  </Link>
                )}
              </header>
              <div className="calendar-rows" id={rowsId} hidden={isFolded}>
                {list.map((entry, index) => (
                  <Row
                    key={entry.fixture.id}
                    entry={entry}
                    clock={clock}
                    now={entry.fixture.status === "finished" ? null : now}
                    timeZone={timeZone}
                    live={liveScores?.[entry.fixture.id]}
                    selected={entry === open}
                    onSelect={select}
                    deferImages={start + index >= 10}
                    favourite={favourite(entry.fixture)}
                    badgesForFixture={fantasy.badgesForFixture}
                    playerIds={fantasy.playerIds}
                  />
                ))}
              </div>
            </div>
          );
        })}
      </section>
      {selected && (
        <CalendarCentre
          view={selected}
          timeZone={timeZone}
          zone={zones.get(selected.kickoff)}
          competition={fixtureCompetition(selected.fixture, index)}
          today={parisDay(now)}
          onClose={close}
        />
      )}
    </>
  );
}

const Empty = ({ text, children }) => (
  <div className="calendar-empty">
    <p>{text}</p>
    {children}
  </div>
);

export default function CalendarPage({ saved = false, record = false }) {
  // Beside the days: « Mes matchs », and what became of the forecasts.
  const aside = saved || record;
  const f = useFootball(),
    { lang, locale, t } = useI18n(),
    // The static page's HTML had no query: none while it hydrates, then the real one (GH #439).
    search = useStaticQuery(useSearchParams());
  const [clockActive, setClockActive] = useState(false);
  const [clockWakeAt, setClockWakeAt] = useState(null);
  const clockEntries = useRef([]);
  // Newly arrived fixtures need the latest sample. The rows already here
  // keep their time prop until a schedule change, even on a score refresh.
  const [rowTime, clock] = useClock(clockActive, clockWakeAt, clockEntries),
    now = clock.sample ?? rowTime,
    today = parisDay(now);
  const todayLabel = t("common.today");
  const matchCount = (n) => t(pluralKey("common.match", n), { count: n });
  const bounds = useMemo(
    () =>
      seasonBounds(
        f.manifest,
        f.season,
        Boolean(
          seasonAfter({
            manifest: f.manifest,
            season: f.season,
            focus: f.focus,
            league: f.filters.league,
          }),
        ),
      ),
    [f.manifest, f.season, f.focus, f.filters.league],
  );
  const place = calendarPlace({
    day: search.get("day"),
    week: search.get("week"),
    today,
    bounds,
  });
  const { week } = place;
  const publication =
    f.manifest.publicationVersion || f.manifest.scouting?.sourceDigest || "";
  const scope = {
    manifest: f.manifest,
    season: f.season,
    focus: f.focus,
    league: f.filters.league,
  };
  const filters = weekFilters({ ...scope, range: week });
  const listKey = JSON.stringify(filters);
  const [attempt, setAttempt] = useState(0);
  const resource = useResource(
    `calendar-week:${publication}:${listKey}:${attempt}`,
    ({ signal } = {}) => readWeek(filters, { signal }),
    !aside,
  );
  // The week shown stays while the same week is read again (a new publication, « Actualiser »): no flash.
  const shown = useRef(null);
  const fresh =
    resource.value && !resource.value.publicationUnsettled
      ? resource.value
      : null;
  useEffect(() => {
    if (fresh) shown.current = { key: listKey, value: fresh };
  }, [fresh, listKey]);
  const kept = shown.current?.key === listKey ? shown.current.value : null;
  const read = fresh || kept;
  const unsettled = Boolean(resource.value?.publicationUnsettled);
  const days = useMemo(
    () => (read ? byDay(read.matches, week) : null),
    [read, week.start],
  );
  const weekDays = useMemo(
    () => Array.from({ length: 7 }, (_, i) => shiftDay(week.start, i)),
    [week.start],
  );
  // On a quiet day the landing page opens the next fixtures this week.
  // Never skip an explicit date or a day missing from a partial read.
  const nextDay =
    !aside &&
    !search.has("day") &&
    !search.has("week") &&
    place.day === today &&
    read?.complete &&
    !days.get(today)?.length
      ? weekDays.find((d) => d > today && days.get(d)?.length)
      : null;
  const day =
    place.day && !place.pick
      ? nextDay || place.day
      : days
        ? weekDays.find((d) => days.get(d)?.length) ||
          (place.day && weekDays.includes(place.day) ? place.day : week.start)
        : null;
  // Selected-day fast path: read the selected day in 1 RTT in parallel with the full week so
  // DayCard paints immediately while 7-day strip counts hydrate asynchronously. Also covers
  // a week truncated before the selected day.
  const needsSelectedDay =
    !aside &&
    Boolean(day) &&
    ((!read && Boolean(place.day && !place.pick)) ||
      (Boolean(read) && !coveredDay(day, read)));
  const dayFilters = needsSelectedDay
    ? weekFilters({ ...scope, range: { start: day, end: day } })
    : null;
  const dayResource = useResource(
    `calendar-day:${publication}:${JSON.stringify(dayFilters)}:${attempt}`,
    ({ signal } = {}) => readWeek(dayFilters, { signal, pages: DAY_PAGES }),
    Boolean(dayFilters),
  );
  const dayRead = dayFilters ? dayResource.value : null;
  const dayError =
    dayFilters &&
    dayResource.error &&
    !dayRead &&
    (!read || !coveredDay(day, read))
      ? dayResource.error
      : null;
  const dayUnsettled = Boolean(
    dayRead?.publicationUnsettled && (!read || !coveredDay(day, read)),
  );
  // The day itself longer than its pages: what was read is shown, said to be cut (never as the whole day).
  const dayCut = Boolean(
    dayRead && !dayRead.publicationUnsettled && !dayRead.complete,
  );
  const entries = useMemo(() => {
    if (read && day && coveredDay(day, read) && days)
      return days.get(day) || [];
    if (dayRead && !dayRead.publicationUnsettled && day) {
      return byDay(dayRead.matches, { start: day, end: day }).get(day) || [];
    }
    return null;
  }, [read, day, days, dayRead]);
  // Cover the whole visible week so unselected day live dots receive both clock ticks and live-score status updates (e.g. finished).
  const weekEntries = useMemo(() => {
    if (!days) return entries || [];
    const list = [];
    for (const d of weekDays) {
      if (coveredDay(d, read)) {
        const dayRows = days.get(d);
        if (dayRows?.length) list.push(...dayRows);
      } else if (d === day && entries?.length) {
        list.push(...entries);
      }
    }
    return list;
  }, [days, weekDays, read, day, entries]);
  useEffect(() => {
    clockEntries.current = weekEntries;
  }, [weekEntries]);
  const liveCandidateIds = useMemo(
    () =>
      weekEntries
        .filter((e) => {
          const st = fixtureState(e.fixture, e.kickoff, now);
          if (
            st === "live" ||
            st === "suspended" ||
            e.fixture.status === "in_play"
          )
            return true;
          return (
            st === "stale" &&
            e.kickoff != null &&
            now - e.kickoff <= PROVISIONAL_SPAN_MS
          );
        })
        // The day shown, then the last to kick off: too many of them, and useLiveScores follows the first ones.
        .sort(
          (a, b) =>
            (b.day === day) - (a.day === day) ||
            (b.kickoff ?? 0) - (a.kickoff ?? 0),
        )
        .map((e) => e.fixture.id),
    [weekEntries, now, day],
  );
  // Their events say what the players of the visitor's squads did: read for those matches of the day shown only.
  const fantasy = useFantasySquads(),
    { badgesForFixture } = fantasy;
  const squadLiveIds = useMemo(
    () =>
      (entries || [])
        .map((e) => e.fixture)
        .filter(
          (fixture) =>
            liveCandidateIds.includes(fixture.id) &&
            badgesForFixture(fixture.home_team?.id, fixture.away_team?.id),
        )
        .map((fixture) => fixture.id),
    [entries, liveCandidateIds, badgesForFixture],
  );
  // Not while a static page hydrates: that render still draws the served day, whose live work would be
  // started for nothing when the address asks for another one (GH #439).
  const staticHydration = useStaticHydration();
  const liveScores = useLiveScores(
    liveCandidateIds,
    !staticHydration && !aside && liveCandidateIds.length > 0,
    squadLiveIds,
  );
  const { hasLiveWindow, nextWakeAt } = useMemo(() => {
    let earliestWake = nextParisMidnightMs(now);
    if (!weekEntries.length)
      return { hasLiveWindow: false, nextWakeAt: earliestWake };
    for (const entry of weekEntries) {
      const state = fixtureState(entry.fixture, entry.kickoff, now);
      if (state === "live") return { hasLiveWindow: true, nextWakeAt: null };
      if (state === "suspended") {
        const ld = liveScores[entry.fixture.id];
        if (
          ld &&
          ld.status !== "scheduled" &&
          ld.status !== "finished" &&
          ld.status !== "abandoned"
        ) {
          return { hasLiveWindow: true, nextWakeAt: null };
        }
      }
      if (state === "upcoming" && entry.kickoff != null) {
        if (entry.kickoff - now <= LIVE_LEAD_MS) {
          return { hasLiveWindow: true, nextWakeAt: null };
        }
        const wake = entry.kickoff - LIVE_LEAD_MS;
        if (wake < earliestWake) earliestWake = wake;
      }
    }
    return { hasLiveWindow: false, nextWakeAt: earliestWake };
  }, [weekEntries, now, liveScores]);
  useEffect(() => {
    setClockActive(hasLiveWindow);
    setClockWakeAt(nextWakeAt);
  }, [hasLiveWindow, nextWakeAt]);
  const [liveOnly, setLiveOnly] = useState(false);
  useEffect(() => {
    setLiveOnly(false);
  }, [day]);
  const isEntryLive = useMemo(
    () => (entry) => {
      const st = fixtureState(entry.fixture, entry.kickoff, now);
      const ld = liveScores[entry.fixture.id];
      if (st === "suspended") {
        return Boolean(
          ld &&
          ld.status !== "scheduled" &&
          ld.status !== "finished" &&
          ld.status !== "abandoned",
        );
      }
      if (st !== "live") return false;
      if (ld?.status === "finished" || ld?.status === "abandoned") return false;
      return entry.fixture.status === "in_play" || ld?.status !== "scheduled";
    },
    [now, liveScores],
  );
  // The day heading and the live filter share one set of fixtures.
  const liveEntries = useMemo(
    () => (entries || []).filter(isEntryLive),
    [entries, isEntryLive],
  );
  const live = liveEntries.length;
  const analysis = !aside && search.get("dayView") === "analysis";
  const activeLiveOnly = liveOnly && live > 0 && !analysis;
  const again = () => {
    setAttempt((n) => n + 1);
    void Promise.resolve(f.refreshManifest?.()).catch(() => {});
  };
  const currentWeek =
    bounds && (today < bounds.start || today > bounds.end)
      ? null
      : week.start <= today && today <= week.end;
  const previousWeek = shiftDay(week.start, -7);
  const nextWeek = shiftDay(week.start, 7);
  const href = (params) =>
    f.href("/matchs/", {
      ...(analysis ? { dayView: "analysis" } : {}),
      ...params,
    });
  const dayHref = (d) => href({ day: d });

  const strip = useRef(null);
  useEffect(() => {
    const days = strip.current;
    const active = days?.querySelector('[aria-current="date"]');
    if (!active) return;
    // Keep the selected day in view when the number of visible dates changes.
    const center = () => {
      days.scrollLeft =
        active.offsetLeft - (days.clientWidth - active.clientWidth) / 2;
    };
    center();
    const observer = new ResizeObserver(center);
    observer.observe(active);
    return () => observer.disconnect();
  }, [day, aside]);
  const dateLabel = (d) =>
    formatLocalizedDate(d, locale, {
      day: "numeric",
      month: "short",
      timeZone: "UTC",
    })
      .replace(" de ", " ")
      .replace(/\.$/, "");
  let body;
  if (record)
    body = (
      <Suspense fallback={<CalendarBodySkeleton />}>
        <ForecastRecord />
      </Suspense>
    );
  else if (saved)
    body = (
      <div className="calendar-saved-list">
        <ResearchLists kind="matches" />
      </div>
    );
  else if (resource.error && !read)
    body = (
      <div role="alert" className="notice notice-warning calendar-error">
        {resource.error}{" "}
        <button className="button button-secondary" onClick={resource.retry}>
          {t("errors.retry")}
        </button>
      </div>
    );
  else if (dayError)
    body = (
      <div role="alert" className="notice notice-warning calendar-error">
        {dayError}{" "}
        <button className="button button-secondary" onClick={dayResource.retry}>
          {t("errors.retry")}
        </button>
      </div>
    );
  else if ((!read && unsettled) || dayUnsettled)
    body = (
      <p role="status" className="calendar-notice">
        {t("calendar.weekUpdating")}{" "}
        <button type="button" className="calendar-pill" onClick={again}>
          {t("ui.refresh")}
        </button>
      </p>
    );
  else if (!day || entries === null) body = <CalendarBodySkeleton />;
  else if (!entries.length && !dayCut) {
    const later = days
        ? weekDays.find((d) => d > day && days.get(d)?.length)
        : null,
      earlier = days
        ? [...weekDays].reverse().find((d) => d < day && days.get(d)?.length)
        : null,
      target = later || earlier,
      // A week cut before its end is never declared empty: its days not read stay in the strip.
      weekEmpty = Boolean(read) && !target && read.complete;
    // Keep moving through empty weeks. At a season boundary the arrows still work both ways.
    const from = search.get("fromWeek");
    const back = from === nextWeek || (bounds && nextWeek > bounds.end);
    const jump = back ? previousWeek : nextWeek;
    body = (
      <Empty
        text={
          weekEmpty
            ? t("calendar.noMatchesWeek")
            : t("calendar.noMatchesDay", { day: dayInSentence(day, lang) })
        }
      >
        {target ? (
          <SamePageLink
            className="calendar-pill is-filled"
            href={dayHref(target)}
          >
            {dayTitle(target, today, lang, todayLabel)}
            <Icon name="right" />
          </SamePageLink>
        ) : weekEmpty &&
          jump !== from &&
          (!back || !bounds || week.start > bounds.start) ? (
          <SamePageLink
            className="calendar-pill is-filled"
            href={href({ week: jump, fromWeek: week.start })}
          >
            {back ? t("calendar.prevWeek") : t("calendar.nextWeek")}
            <Icon name="right" />
          </SamePageLink>
        ) : null}
      </Empty>
    );
  } else {
    const displayedEntries = activeLiveOnly ? liveEntries : entries;
    body = (
      <>
        {unsettled && (
          <p role="status" className="calendar-notice">
            {t("calendar.weekUpdating")}{" "}
            <button type="button" className="calendar-pill" onClick={again}>
              {t("ui.refresh")}
            </button>
          </p>
        )}
        {dayCut && (
          <p role="status" className="calendar-notice">
            {t("calendar.tooManyMatches")}
          </p>
        )}
        {analysis && (
          <Suspense fallback={<CalendarBodySkeleton />}>
            <DayAnalysis key={day} entries={entries} />
          </Suspense>
        )}
        {!analysis && displayedEntries.length > 0 && (
          <DayCard
            key={day}
            entries={displayedEntries}
            clock={clock}
            now={rowTime}
            day={day}
            fantasy={fantasy}
            liveScores={liveScores}
            isEntryLive={isEntryLive}
          />
        )}
        {/* The static page's HTML is this day's whatever the address asks. */}
        <LiveFirstScript
          kickoffs={entries
            .filter(
              (e) =>
                e.kickoff !== null &&
                AWAITS_SCORE.has(fixtureState(e.fixture, e.kickoff, now)),
            )
            .map((e) => e.kickoff)}
          drawn={{ season: f.season, focus: f.focus, day }}
          finalSpan={FINAL_SPAN_MS}
        />
      </>
    );
  }

  return (
    <div className="calendar" aria-busy={resource.loading || undefined}>
      <header className="calendar-head calendar-day-head">
        <h1 className="sr-only">{t("nav.calendar")}</h1>
        <h2 className="sr-only">
          {record
            ? t("calendar.record")
            : saved
              ? t("calendar.myMatches")
              : t("calendar.fixtures")}
          {day && " · " + dayTitle(day, today, lang, todayLabel)}
        </h2>
        {!aside && <CalendarBar />}
        <div
          className="calendar-strip"
          role="group"
          aria-label={t("calendar.weekOfAria", { week: weekTitle(week, lang) })}
        >
          <SamePageLink
            className="calendar-arrow"
            aria-label={t("calendar.prevWeek")}
            href={href({ week: previousWeek })}
          >
            <Icon name="left" />
          </SamePageLink>
          <div ref={strip} className="calendar-days">
            {weekDays.map((d) => {
              const dayFallbackKnown =
                d === day &&
                Boolean(
                  dayRead &&
                  !dayRead.publicationUnsettled &&
                  dayRead.complete &&
                  Array.isArray(entries),
                );
              const known =
                (Boolean(days) && coveredDay(d, read)) || dayFallbackKnown;
              const dayList =
                Boolean(days) && coveredDay(d, read)
                  ? days.get(d) || []
                  : dayFallbackKnown
                    ? entries
                    : [];
              const n = dayList.length;
              const hasLive = d === day ? live > 0 : dayList.some(isEntryLive);
              const count = !known ? "" : n ? matchCount(n) : "—";
              return (
                <SamePageLink
                  key={d}
                  className={`calendar-day${d === today ? " is-today" : ""}${known && !n ? " is-empty" : ""}${hasLive ? " has-live" : ""}`}
                  aria-current={!aside && d === day ? "date" : undefined}
                  aria-label={`${dayTitle(d, today, lang, todayLabel)}${count && count !== "—" ? `, ${count}` : ""}${hasLive ? `, ${t("common.live")}` : ""}`}
                  title={`${dayTitle(d, today, lang, todayLabel)}${count ? ` · ${count}` : ""}`}
                  href={dayHref(d)}
                >
                  {dateLabel(d)}
                  {hasLive && (
                    <span className="calendar-day-live" aria-hidden="true" />
                  )}
                </SamePageLink>
              );
            })}
          </div>
          <SamePageLink
            className="calendar-arrow"
            aria-label={t("calendar.nextWeek")}
            href={href({ week: nextWeek })}
          >
            <Icon name="right" />
          </SamePageLink>
        </div>
        <div className="calendar-actions">
          {currentWeek === false && (
            <SamePageLink
              className="calendar-pill calendar-today"
              href={dayHref(today)}
              aria-label={todayLabel}
              title={todayLabel}
            >
              <Icon name="reset" />
              <span>{todayLabel}</span>
            </SamePageLink>
          )}
          {live > 0 && !aside && !analysis && (
            <button
              type="button"
              className={`calendar-pill calendar-live-filter${activeLiveOnly ? " is-filled" : ""}`}
              aria-pressed={activeLiveOnly}
              aria-label={`${t("common.live")} (${live})`}
              data-live-filter=""
              onClick={() => setLiveOnly((v) => !v)}
            >
              <i aria-hidden="true" />
              <span className="calendar-live-title">{t("common.live")} </span>(
              {live})
            </button>
          )}
          {!aside && day && (
            <SamePageLink
              className={`calendar-pill calendar-analysis${analysis ? " is-filled" : ""}`}
              title={t("calendar.analysis")}
              aria-label={t("calendar.analysis")}
              aria-current={analysis ? "true" : undefined}
              href={href({ day, dayView: analysis ? "" : "analysis" })}
            >
              <Icon name="activity" />
              <span className="calendar-live-title">
                {t("calendar.analysis")}
              </span>
            </SamePageLink>
          )}
          {!saved && (
            <SamePageLink
              className={`calendar-pill calendar-record${record ? " is-filled" : ""}`}
              title={t("calendar.record")}
              aria-label={t("calendar.record")}
              aria-current={record ? "page" : undefined}
              href={
                record
                  ? dayHref(day || week.start)
                  : href({ tab: "record", dayView: "" })
              }
            >
              <Icon name="target" />
              <span className="calendar-live-title">
                {t("calendar.record")}
              </span>
            </SamePageLink>
          )}
          <SamePageLink
            className={`calendar-pill calendar-saved${saved ? " is-filled" : ""}`}
            title={t("calendar.myMatches")}
            aria-label={t("calendar.myMatches")}
            aria-current={saved ? "page" : undefined}
            href={
              saved
                ? dayHref(day || week.start)
                : href({ tab: "saved", day: day || "" })
            }
          >
            <Icon name="bookmark" />
          </SamePageLink>

          {!aside && entries && (
            <span className="calendar-day-summary">
              {dayCut
                ? entries.length
                  ? t("calendar.atLeastMatches", {
                      matches: matchCount(entries.length),
                    })
                  : t("calendar.incompleteList")
                : matchCount(activeLiveOnly ? live : entries.length)}
            </span>
          )}
        </div>
      </header>
      <div className="calendar-board">{body}</div>
    </div>
  );
}
