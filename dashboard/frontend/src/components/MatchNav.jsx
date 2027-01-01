"use client";
/* The match page's head (FAILURE_MODES § 63.6, direction C « Le fil des matchs » chosen by hugo): the way back, the
 * competition's button (its round picker, every round's matches with a club search over the whole season), the
 * page's actions, then the thread of matches: the previous and next matches in kick-off order (into the
 * neighbouring round at either end) around a strip of the six before and six after. Without the season's list the
 * button is plain text and there is no thread. */
import React, {
  memo,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useFootballData } from "../hooks/FootballContext.jsx";
import useLiveScores from "../hooks/useLiveScores.js";
import { useStaticQuery, useStaticTime } from "../hooks/useStaticRender.js";
import { clubLabel } from "../services/club-names.js";
import { useResource } from "../services/resources.js";
import {
  isLiveWindow,
  isProvisionalFallbackWindow,
} from "../services/live-client.js";
import { liveTickState } from "../services/match-live.js";
import { forecastPercentages, matchForecast } from "../services/cup-matches.js";
import { liveForecast } from "../services/forecasts.js";
import {
  PUBLICATION_UNAVAILABLE,
  isExplicitPublication,
} from "../services/publication-change.js";
import { roundLabel } from "../services/competition-matchdays.js";
import {
  loadMatchNav,
  navPenalties,
  navPosition,
  navRounds,
  navSearch,
  recoverMatchNavUnpinned,
} from "../services/match-nav.js";
import { number } from "../services/format.js";
import { withoutResult } from "../services/fixtures.js";
import { ClubCrest, Modal } from "./UI.jsx";
import Icon from "./Icon.jsx";
import { useI18n } from "../i18n/I18nProvider.jsx";
import { pluralKey } from "../i18n/engine.js";
import {
  formatClock,
  formatLocalizedDate,
  useVisitorTimeZone,
} from "../i18n/formatters.js";
import { localizeRoundLabel } from "../i18n/details-client.js";
import s from "./MatchNav.module.css";

const instant = (m) => {
  const value = Date.parse(m.timeUtc || m.date || "");
  return Number.isFinite(value) ? new Date(value) : null;
};
const finished = (m) =>
  ["finished", "abandoned", "awarded", "canceled", "postponed"].includes(
    m.status,
  );
const needsLiveScore = (m, now) =>
  m.status === "in_play" ||
  isLiveWindow(m, now) ||
  isProvisionalFallbackWindow(m, now);
const played = (m) =>
  m.status !== "not_started" && m.home.score != null && m.away.score != null;
const day = (m, locale, timeZone = "Europe/Paris") =>
  instant(m)
    ? formatLocalizedDate(instant(m), locale, {
        day: "numeric",
        month: "short",
        // A date without its time is the same day everywhere.
        timeZone: m.timeUtc ? timeZone : "UTC",
      })
    : "";
const shortWeek = (group, locale) =>
  formatLocalizedDate(`${group.name}T12:00:00Z`, locale, {
    day: "numeric",
    month: "short",
    timeZone: "UTC",
  });
const short = (group, td, locale) =>
  /^\d+$/.test(group.name)
    ? group.name
    : group.weekly
      ? shortWeek(group, locale)
      : localizeRoundLabel(group.label, td, locale);

function useMatchHref(league, season) {
  const f = useFootballData();
  const view = useStaticQuery(useSearchParams()).get("view");
  return useCallback(
    (m, { isLive = false } = {}) =>
      f.href("/matchs/", {
        tab:
          m.status === "not_started" && !isLive && !withoutResult(m)
            ? "upcoming"
            : "results",
        id: m.id,
        competition: league,
        sourceSeason: season,
        ...(view ? { view } : {}),
      }),
    [f, league, season, view],
  );
}

const Step = memo(function Step({ match, href, direction, liveData, now }) {
  const i18n = useI18n();
  const { td } = i18n;
  const timeZone = useVisitorTimeZone();
  const previous = direction === "previous";
  if (!match)
    return (
      <span className={`${s.step} ${s.stepOff}`} aria-hidden="true">
        <Icon name={previous ? "back" : "arrow"} />
      </span>
    );
  const { description, showLive } = matchDisplay(
    match,
    liveData,
    now,
    i18n,
    timeZone,
  );
  const label = `${previous ? td("match.prevMatch") : td("match.nextMatch")} : ${description}`;
  return (
    <Link
      className={s.step}
      href={href(match, { isLive: showLive })}
      aria-label={label}
      title={label}
      prefetch={false}
    >
      <Icon name={previous ? "back" : "arrow"} />
    </Link>
  );
});

/** A round's short name on a tile: « J14 » for a numbered round, omitted for weekly groups (the tile already shows the match date), else its label. */
const roundTag = (group, t, td, locale) =>
  /^\d+$/.test(group.name)
    ? t("common.matchdayShort", { day: group.name })
    : group.weekly
      ? ""
      : localizeRoundLabel(group.label, td, locale);

const OFF_STATUS_KEYS = {
  postponed: "calendar.postponed",
  canceled: "calendar.canceled",
  abandoned: "calendar.abandoned",
  awarded: "calendar.awarded",
  suspended: "calendar.suspended",
};
const offStatusLabel = (match, t) =>
  withoutResult(match)
    ? t("calendar.withoutResult")
    : OFF_STATUS_KEYS[match?.status]
      ? t(OFF_STATUS_KEYS[match.status])
      : null;

const terminalFeed = (entry) =>
  entry?.status === "finished" || entry?.status === "abandoned";

// Tiles, arrows and picker links must agree about the score, status and destination.
function matchDisplay(
  match,
  liveData,
  now,
  { t, td, locale },
  timeZone,
  current = false,
) {
  // An unplayed fixture can expire on the calendar before its provisional final expires.
  const isFinished =
    finished(match) ||
    (withoutResult(match) &&
      !(terminalFeed(liveData) && isProvisionalFallbackWindow(match, now)));
  const coreScore = played(match);
  const inWindow = now == null || isLiveWindow(match, now);
  const hasFeedLive = Boolean(liveData && liveData.status !== "scheduled");
  const showLive =
    !isFinished &&
    (inWindow
      ? hasFeedLive || match.status === "in_play"
      : terminalFeed(liveData) || (current && hasFeedLive));
  const offLabel =
    (!coreScore || match.status === "suspended") && !showLive
      ? offStatusLabel(match, t)
      : null;
  const tick = showLive
    ? liveTickState(liveData, { isLive: true, kickoffText: "", t, now })
    : null;
  const scores =
    tick?.scores ?? (coreScore ? [match.home.score, match.away.score] : null);
  const penalties =
    tick?.penalties ?? (match.status === "finished" ? match.penalties : null);
  const penSuffix = penalties
    ? ` (${penalties[0]}–${penalties[1]} ${t("common.penaltiesShort")})`
    : "";
  const result = scores
    ? `${scores[0]}–${scores[1]}${penSuffix}`
    : td("match.vsWord");
  const kickoff =
    !scores && !tick && !offLabel && match.timeUtc && instant(match)
      ? formatClock(instant(match), locale, timeZone)
      : null;
  const status =
    tick?.clock ||
    offLabel ||
    (!scores ? `${day(match, locale, timeZone)} ${kickoff || "–"}` : "");
  const description = `${match.home.name} ${result} ${match.away.name}${status ? `, ${status}` : ""}`;
  return {
    isFinished,
    coreScore,
    showLive,
    tick,
    offLabel,
    scores,
    penalties,
    penSuffix,
    kickoff,
    description,
  };
}

/** Its props are all that a tile reads from the strip: a live message changes `liveData` for one match, and only that
 * tile is drawn again. */
const Tile = memo(function Tile({
  match,
  group,
  current,
  href,
  liveData = null,
  now = null,
  inplayModel = null,
}) {
  const i18n = useI18n();
  const { t, td, locale } = i18n;
  const timeZone = useVisitorTimeZone();
  const {
    isFinished,
    coreScore,
    showLive,
    tick,
    offLabel,
    scores,
    penalties,
    kickoff,
    description,
  } = matchDisplay(match, liveData, now, i18n, timeZone, current);
  const hx = Number.isFinite(match.home?.xg) ? match.home.xg : null;
  const ax = Number.isFinite(match.away?.xg) ? match.away.xg : null;
  const showXg =
    coreScore && !showLive && hx != null && ax != null && hx + ax > 0;
  const computedLiveForecast =
    showLive && tick?.tone !== "over"
      ? liveForecast(match.forecast, match.rates, liveData, inplayModel, {
          now,
        })
      : null;
  const activeForecast = isFinished
    ? null
    : showLive
      ? tick?.tone === "over"
        ? null
        : inplayModel && scores
          ? computedLiveForecast?.isLive
            ? computedLiveForecast
            : null
          : computedLiveForecast
      : coreScore || offLabel
        ? null
        : match.forecast || null;
  const odds = matchForecast(activeForecast)
    ? forecastPercentages(activeForecast, activeForecast.isLive)
    : null;
  const isLiveOdds = Boolean(activeForecast?.isLive);
  const oddsAriaSuffix = odds
    ? `, ${t(
        isLiveOdds ? "home.liveForecastAria" : "home.preMatchForecastAria",
        {
          home: match.home.name,
          homePct: odds.home,
          drawPct: odds.draw,
          away: match.away.name,
          awayPct: odds.away,
        },
      )}`
    : "";
  const tag = roundTag(group, t, td, locale);
  const sep = tag ? " · " : "";
  return (
    <li>
      <Link
        className={s.tile}
        href={href(match, { isLive: showLive })}
        data-match-tile={match.id}
        data-live-tone={showLive && tick?.tone ? tick.tone : undefined}
        aria-current={current ? "page" : undefined}
        aria-label={description + oddsAriaSuffix}
        prefetch={false}
      >
        <small className={s.tileHead}>
          <span className={s.tileMeta}>
            {tag}
            {showLive && tick?.tone ? (
              <>
                {sep}
                <span className={s.tileLive} data-tone={tick.tone}>
                  {tick.showDot && <i aria-hidden="true" />}
                  {tick.clock}
                </span>
              </>
            ) : offLabel ? (
              <>
                {sep}
                <span>{offLabel}</span>
              </>
            ) : (
              <>
                {sep}
                {day(match, locale, timeZone)}
                {kickoff ? ` · ${kickoff}` : ""}
              </>
            )}
          </span>
          {odds && (
            <span className={s.draw}>
              {`${t("filters.result.draw")} ${odds.draw} %`}
            </span>
          )}
        </small>
        {[match.home, match.away].map((side, i) => (
          <span key={i} className={s.tileSide}>
            <ClubCrest club={side} size={16} />
            <span className={s.tileName} title={side.name}>
              {clubLabel(side.name)}
            </span>
            {showXg && (
              <small className={s.xg}>{number(i ? ax : hx, 2)} xG</small>
            )}
            {!showXg && odds && (
              <small className={s.prob} data-side={i === 0 ? "home" : "away"}>
                {`${i === 0 ? odds.home : odds.away} %`}
              </small>
            )}
            {scores && (
              <strong className={s.score}>
                {number(scores[i])}
                {penalties ? ` (${number(penalties[i])})` : ""}
              </strong>
            )}
          </span>
        ))}
      </Link>
    </li>
  );
});

function Row({
  match,
  current,
  href,
  onPick,
  showDay = false,
  liveData = null,
  now = null,
}) {
  const i18n = useI18n();
  const { td, locale } = i18n;
  const timeZone = useVisitorTimeZone();
  const { showLive, tick, offLabel, scores, penSuffix, kickoff, description } =
    matchDisplay(match, liveData, now, i18n, timeZone, current);
  return (
    <li>
      <Link
        className={s.row}
        href={href(match, { isLive: showLive })}
        aria-current={current ? "page" : undefined}
        aria-label={description}
        prefetch={false}
        onClick={onPick}
        data-day={showDay || undefined}
      >
        {showDay && (
          <span className={s.rowDay}>{day(match, locale, timeZone)}</span>
        )}
        <span className={`${s.rowTeam} ${s.rowHome}`}>
          <span title={match.home.name}>{clubLabel(match.home.name)}</span>
          <ClubCrest club={match.home} size={20} />
        </span>
        <strong className={scores ? s.score : s.kickoff}>
          {scores
            ? `${number(scores[0])} – ${number(scores[1])}${penSuffix}${offLabel ? ` · ${offLabel}` : ""}`
            : tick?.clock || offLabel || kickoff || td("match.upcomingLower")}
        </strong>
        <span className={s.rowTeam}>
          <ClubCrest club={match.away} size={20} />
          <span title={match.away.name}>{clubLabel(match.away.name)}</span>
        </span>
      </Link>
    </li>
  );
}

/** A round's matches under the day they are played. */
function Days({
  matches,
  current,
  href,
  onPick,
  liveByMatch = null,
  now = null,
}) {
  const { td, locale } = useI18n();
  const timeZone = useVisitorTimeZone();
  const days = [];
  for (const m of matches) {
    const name = instant(m)
      ? formatLocalizedDate(instant(m), locale, {
          weekday: "long",
          day: "numeric",
          month: "long",
          timeZone: m.timeUtc ? timeZone : "UTC",
        })
      : td("match.dateTbd");
    if (days.at(-1)?.name !== name) days.push({ name, matches: [] });
    days.at(-1).matches.push(m);
  }
  return days.map((d) => (
    <section key={d.name} className={s.day}>
      <h4>{d.name}</h4>
      <ul className={s.list}>
        {d.matches.map((m) => (
          <Row
            key={m.id}
            match={m}
            current={m.id === current}
            href={href}
            onPick={onPick}
            liveData={liveByMatch?.[m.id] || null}
            now={now}
          />
        ))}
      </ul>
    </section>
  ));
}

const numbered = (g) => /^\d+$/.test(g.name);
/** Rounds per row of the numbered grid on a computer: one row up to 19, else rows as even as can be (17 + 17 for 34). */
const perRow = (n) => Math.ceil(n / Math.ceil(n / 19));

function Picker({
  title,
  logo,
  groups,
  current,
  currentGroup,
  href,
  onClose,
  liveByMatch = null,
  now = null,
}) {
  const words = useI18n();
  const { td, locale } = words;
  const timeZone = useVisitorTimeZone();
  const [selected, setSelected] = useState(currentGroup.key);
  const [query, setQuery] = useState("");
  const grid = useRef(null);
  const at = groups.findIndex((g) => g.key === selected);
  const group = groups[at] || currentGroup;
  const found = useMemo(() => navSearch(groups, query), [groups, query]);
  const allNumbered = groups.every(numbered);
  // A canceled or expired fixture has no result and is no longer ahead.
  const counted = (match) => {
    if (finished(match))
      return (
        (match.status === "finished" || match.status === "awarded") &&
        played(match)
      );
    const feed = liveByMatch?.[match.id];
    if (feed?.status !== "finished") return false;
    return matchDisplay(match, feed, now, words, timeZone).tick?.scores != null;
  };
  const complete = (g) => g.matches.every(counted);
  const upcoming = (g) =>
    g.matches.some((match) => {
      const feed = liveByMatch?.[match.id];
      return (
        match.status === "not_started" &&
        (!feed || feed.status === "scheduled") &&
        !withoutResult(match, now ?? undefined)
      );
    });
  const nextKey = groups.find(upcoming)?.key;
  const done = groups.filter(complete).length;
  const move = (by, focus = false) => {
    const next = groups[Math.min(groups.length - 1, Math.max(0, at + by))];
    if (!next) return;
    setSelected(next.key);
    if (focus)
      queueMicrotask(() =>
        grid.current
          ?.querySelector(`[data-round="${CSS.escape(next.key)}"]`)
          ?.focus(),
      );
  };
  const searching = query.trim().length > 0;
  const byRound = searching
    ? groups
        .map((g) => ({
          group: g,
          matches: found.filter((f) => f.group === g).map((f) => f.match),
        }))
        .filter((g) => g.matches.length)
    : [];
  const span = (g) => {
    const first = day(g.matches[0], locale, timeZone),
      last = day(g.matches.at(-1), locale, timeZone);
    return first === last ? first : `${first} – ${last}`;
  };
  const state = (g) => {
    const n = g.matches.filter(counted).length;
    if (n === g.matches.length)
      return td(pluralKey("match.matchesPlayed", n), { count: n });
    return n || !upcoming(g)
      ? td(pluralKey("match.playedOf", n), {
          played: n,
          total: g.matches.length,
        })
      : td("match.upcomingLower");
  };
  const groupLabel = (g) => localizeRoundLabel(g.label, td, locale);
  return (
    <Modal
      title={title}
      onClose={onClose}
      className={s.picker}
      header={
        <h2 className={s.pickerTitle}>
          {logo}
          <span className={s.pickerName}>{title}</span>
        </h2>
      }
    >
      <label className={s.search}>
        <Icon name="search" />
        <input
          className={s.searchInput}
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder={td("match.searchTeamPlaceholder")}
          aria-label={td("match.searchTeamPlaceholder")}
          autoComplete="off"
        />
      </label>
      {!searching && (
        <>
          <div
            ref={grid}
            className={s.rounds}
            role="group"
            aria-label={td("match.matchdaysAria")}
            data-numbered={allNumbered || undefined}
            style={
              allNumbered
                ? { "--round-cols": perRow(groups.length) }
                : undefined
            }
            onKeyDown={(e) => {
              if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
              e.preventDefault();
              move(e.key === "ArrowLeft" ? -1 : 1, true);
            }}
          >
            {groups.map((g) => {
              const gLabel = groupLabel(g);
              return (
                <button
                  key={g.key}
                  type="button"
                  data-round={g.key}
                  className={s.round}
                  aria-pressed={g.key === group.key}
                  aria-label={gLabel}
                  title={`${gLabel} · ${span(g)}`}
                  data-state={
                    complete(g)
                      ? "played"
                      : g.key === nextKey
                        ? "next"
                        : undefined
                  }
                  data-current={g.key === currentGroup.key || undefined}
                  tabIndex={g.key === group.key ? 0 : -1}
                  onClick={() => setSelected(g.key)}
                >
                  {short(g, td, locale)}
                </button>
              );
            })}
          </div>
          {allNumbered && (
            <div className={s.progress} data-round-progress="">
              <i aria-hidden="true">
                <b style={{ width: `${(done / groups.length) * 100}%` }} />
              </i>
              <span>
                {td(pluralKey("match.roundsPlayed", done), {
                  done,
                  total: groups.length,
                })}
              </span>
            </div>
          )}
          <div className={s.groupHead}>
            <div>
              <h3>{groupLabel(group)}</h3>
              <small>
                {span(group)} · {state(group)}
              </small>
            </div>
            <button
              type="button"
              className={s.roundStep}
              onClick={() => move(-1)}
              disabled={at <= 0}
              aria-label={td("match.prevRound")}
            >
              <Icon name="back" />
            </button>
            <button
              type="button"
              className={s.roundStep}
              onClick={() => move(1)}
              disabled={at >= groups.length - 1}
              aria-label={td("match.nextRound")}
            >
              <Icon name="arrow" />
            </button>
          </div>
          <Days
            matches={group.matches}
            current={current}
            href={href}
            onPick={onClose}
            liveByMatch={liveByMatch}
            now={now}
          />
        </>
      )}
      {searching &&
        (byRound.length ? (
          byRound.map(({ group: g, matches }) => (
            <section key={g.key} className={s.found}>
              <h3 className={s.foundHead}>
                <span>{groupLabel(g)}</span>
                <small>{span({ matches })}</small>
              </h3>
              <ul className={s.list}>
                {matches.map((m) => (
                  <Row
                    key={m.id}
                    match={m}
                    current={m.id === current}
                    href={href}
                    onPick={onClose}
                    showDay
                    liveData={liveByMatch?.[m.id] || null}
                    now={now}
                  />
                ))}
              </ul>
            </section>
          ))
        ) : (
          <p className={s.none}>{td("match.noTeamFound")}</p>
        ))}
    </Modal>
  );
}

/** The tiles around the current match: up to `around` before and after, in the season's order. */
function windowOf(groups, id, around = 6) {
  const order = groups.flatMap((group) =>
    group.matches.map((match) => ({ match, group })),
  );
  const at = order.findIndex((item) => item.match.id === id);
  return at < 0 ? [] : order.slice(Math.max(0, at - around), at + around + 1);
}

function Thread({
  tiles,
  position,
  current,
  href,
  liveByMatch,
  now,
  inplayModel,
}) {
  const { td } = useI18n();
  const strip = useRef(null);
  // The current tile in the middle of the strip, without moving the page.
  useLayoutEffect(() => {
    const box = strip.current,
      tile = box?.querySelector('[aria-current="page"]');
    if (!box || !tile) return;
    const li = tile.parentElement;
    box.scrollLeft = li.offsetLeft - (box.clientWidth - li.offsetWidth) / 2;
  }, [current, tiles]);
  return (
    <nav className={s.thread} aria-label={td("match.competitionMatchesAria")}>
      <Step
        match={position.previous}
        href={href}
        direction="previous"
        liveData={liveByMatch[position.previous?.id]}
        now={now}
      />
      <ol ref={strip} className={s.strip} data-match-strip="">
        {tiles.map(({ match, group }) => (
          <Tile
            key={match.id}
            match={match}
            group={group}
            current={match.id === current}
            href={href}
            liveData={liveByMatch[match.id] || null}
            now={now}
            inplayModel={inplayModel}
          />
        ))}
      </ol>
      <Step
        match={position.next}
        href={href}
        direction="next"
        liveData={liveByMatch[position.next?.id]}
        now={now}
      />
    </nav>
  );
}

/** The head of the match page: `back` (the way back), `logo` (the competition's), `actions` (report, bookmark). */
export default function MatchHead({
  match,
  competition,
  back,
  logo,
  actions,
  renderBanner,
  currentLive = null,
}) {
  const f = useFootballData();
  const { t, td, locale } = useI18n();
  const league = match.leagueId || competition?.id || "";
  const season = match.season || "";
  const pubVersion = f.manifest?.publicationVersion || "";
  const resource = useResource(
    `match-nav:${league}:${season}:${pubVersion}`,
    ({ signal }) => loadMatchNav(f, { league, season }, { signal }),
    Boolean(league && season && f.statusKnown),
  );
  // PL-75 / P3-1: when a mid-session 409 publication flip stalls loadMatchNav on manifest N,
  // recover from unpinned /api/fixtures into local fallback state without mutating N caches.
  // Keep fallback visible across pubVersion changes until the new resource resolves (or explicit pub / scope change).
  const [fallback, setFallback] = useState(null);
  useEffect(() => {
    setFallback(null);
  }, [league, season]);
  useEffect(() => {
    if (resource.value || isExplicitPublication(pubVersion)) setFallback(null);
  }, [resource.value, pubVersion]);
  const needsRecovery = Boolean(
    league &&
    season &&
    !resource.value &&
    resource.error === PUBLICATION_UNAVAILABLE &&
    !isExplicitPublication(pubVersion),
  );
  useEffect(() => {
    if (!needsRecovery) return;
    const ac = new AbortController();
    let retryTimer = null;
    const attempt = (retriesLeft) => {
      recoverMatchNavUnpinned({ league, season }, { signal: ac.signal })
        .then((data) => {
          if (!ac.signal.aborted && data?.matches?.length) setFallback(data);
        })
        .catch(() => {
          if (!ac.signal.aborted && retriesLeft > 0) {
            retryTimer = window.setTimeout(
              () => attempt(retriesLeft - 1),
              2_000,
            );
          }
        });
    };
    attempt(1);
    return () => {
      ac.abort();
      if (retryTimer != null) window.clearTimeout(retryTimer);
    };
  }, [needsRecovery, league, season]);
  const navData = resource.value || fallback;
  const groups = useMemo(() => {
    const built = navRounds(navData);
    // Keep the active match's tile & picker row in sync with MatchDetail's authoritative summary
    // (e.g. after live-to-core handoff while /api/fixtures/season still holds the cached pre-handoff fixture).
    if (!match?.id || (!finished(match) && !played(match))) return built;
    let changed = false;
    const synced = built.map((group) => {
      if (!group.matches.some((m) => m.id === match.id)) return group;
      const matches = group.matches.map((m) => {
        if (m.id !== match.id) return m;
        const nextStatus = match.status || m.status;
        // Preserve explicit null score corrections (e.g. canceled match clearing cached 1–1; Astra #2).
        const nextHomeScore = Object.hasOwn(match.home || {}, "score")
          ? match.home.score
          : m.home.score;
        const nextAwayScore = Object.hasOwn(match.away || {}, "score")
          ? match.away.score
          : m.away.score;
        const penalties = navPenalties(match);
        const sameGoals =
          m.home.score === nextHomeScore && m.away.score === nextAwayScore;
        // Never promote an in-progress tally to a final shoot-out at handoff.
        const inherit =
          sameGoals &&
          (nextStatus !== "finished" ||
            (m.status === "finished" &&
              m.home.id === match.home?.id &&
              m.away.id === match.away?.id &&
              m.penalties?.[0] !== m.penalties?.[1]));
        const nextPenalties =
          penalties === undefined && inherit ? m.penalties : penalties;
        const nextHomeXg = Number.isFinite(match.home?.xg)
          ? match.home.xg
          : m.home.xg;
        const nextAwayXg = Number.isFinite(match.away?.xg)
          ? match.away.xg
          : m.away.xg;
        if (
          m.status === nextStatus &&
          m.penalties === nextPenalties &&
          sameGoals &&
          m.home.xg === nextHomeXg &&
          m.away.xg === nextAwayXg
        ) {
          return m;
        }
        changed = true;
        return {
          ...m,
          status: nextStatus,
          penalties: nextPenalties,
          home: { ...m.home, score: nextHomeScore, xg: nextHomeXg },
          away: { ...m.away, score: nextAwayScore, xg: nextAwayXg },
        };
      });
      return { ...group, matches };
    });
    return changed ? synced : built;
  }, [navData, match]);
  const position = useMemo(
    () => navPosition(groups, match.id),
    [groups, match.id],
  );
  const [clock, setNow] = useState(() => Date.now());
  const now = useStaticTime(clock);
  const tiles = useMemo(() => windowOf(groups, match.id), [groups, match.id]);
  const allMatches = useMemo(() => groups.flatMap((g) => g.matches), [groups]);
  const liveTileIds = useMemo(
    () => allMatches.filter((m) => needsLiveScore(m, now)).map((m) => m.id),
    [allMatches, now],
  );
  useEffect(() => {
    if (liveTileIds.length) {
      const id = window.setInterval(() => setNow(Date.now()), 30_000);
      return () => window.clearInterval(id);
    }
    const curNow = Math.max(now, Date.now());
    if (allMatches.some((m) => needsLiveScore(m, curNow))) {
      setNow(curNow);
      return undefined;
    }
    let nextWake = Infinity;
    for (const m of allMatches) {
      if (finished(m)) continue;
      const ko = Date.parse(m.timeUtc || "");
      if (!Number.isFinite(ko)) continue;
      const openAt = ko - 30 * 60 * 1000;
      if (openAt > curNow && openAt < nextWake) nextWake = openAt;
    }
    if (!Number.isFinite(nextWake)) return undefined;
    const delay = Math.min(3_600_000, Math.max(1_000, nextWake - curNow));
    const timer = window.setTimeout(() => setNow(Date.now()), delay);
    return () => window.clearTimeout(timer);
  }, [liveTileIds.length, allMatches, now]);
  const liveScores = useLiveScores(liveTileIds, liveTileIds.length > 0);
  // LP-10: merge MatchDetail's authoritative live state for the current match over batch liveScores
  // so the active tile never lags behind or contradicts the hero scoreboard.
  const liveByMatch = useMemo(() => {
    const fixture =
      tiles.find((item) => item.match.id === match.id)?.match || match;
    const batch = liveScores[match.id];
    const hasCurrent = currentLive?.match === match.id;
    // Outside the window, a batch can only correct a terminal result. The detail feed remains authoritative.
    if (
      batch &&
      !terminalFeed(batch) &&
      now != null &&
      !isLiveWindow(fixture, now)
    )
      return { ...liveScores, [match.id]: hasCurrent ? currentLive : null };
    if (!hasCurrent) return liveScores;
    const batchGen = Number.isFinite(batch?.generation)
      ? batch.generation
      : null;
    const curGen = Number.isFinite(currentLive?.generation)
      ? currentLive.generation
      : null;
    const batchNewer = Boolean(
      batch &&
      (batchGen !== null && curGen !== null && batchGen !== curGen
        ? batchGen > curGen
        : (batch.revision ?? 0) > (currentLive.revision ?? 0)),
    );
    return { ...liveScores, [match.id]: batchNewer ? batch : currentLive };
  }, [liveScores, currentLive, match, now, tiles]);
  const href = useMatchHref(league, season);
  const [open, setOpen] = useState(false);
  const [showThread, setShowThread] = useState(false);
  useEffect(() => {
    setOpen(false);
    setShowThread(false);
  }, [match.id]);
  const name = match.league || competition?.name || t("ui.competition");
  const compact = Boolean(renderBanner);
  // Reuse the same corrected score as the match picker.
  const final =
    compact && match.status === "finished"
      ? allMatches.find((m) => m.id === match.id)
      : null;
  const finalPenalties =
    final?.penalties && final.penalties[0] !== final.penalties[1]
      ? final.penalties
      : null;
  // The match says its round itself: written before the season's list is there, which only adds the picker.
  const own = String(match.roundName ?? "").trim();
  const round = position
    ? position.group.label
    : own && roundLabel(own, match.hasPlayoff === true);
  const label = (
    <>
      {!compact && logo}
      <span className={s.centerName}>{name}</span>
      {season && !compact && <span className={s.centerSeason}>{season}</span>}
      {round && (
        <>
          <span className={s.centerDot} aria-hidden="true">
            ·
          </span>
          <span>{localizeRoundLabel(round, td, locale)}</span>
          {position && <Icon name="chevron" />}
        </>
      )}
    </>
  );
  const loading = Boolean(league && season) && resource.loading && !navData;
  const picker = position ? (
    <button
      type="button"
      className={s.center}
      data-match-picker=""
      data-league={league || undefined}
      onClick={() => setOpen(true)}
      aria-haspopup="dialog"
      aria-expanded={open}
    >
      {label}
    </button>
  ) : (
    <span
      className={`${s.center} ${s.centerStatic}`}
      data-league={league || undefined}
    >
      {label}
    </span>
  );
  return (
    <div className="match-head">
      <div className={s.top}>
        <div className={s.crumbs}>
          {back}
          {!compact && picker}
          {compact && position && (
            <button
              type="button"
              className="ms-fixture-toggle"
              aria-expanded={showThread}
              aria-label={td("match.competitionMatchesAria")}
              title={td("match.competitionMatchesAria")}
              onClick={() => setShowThread((value) => !value)}
            >
              <Icon name="calendar" />
            </button>
          )}
        </div>
        <div className={`${s.actions} match-head-actions`}>{actions}</div>
      </div>
      {loading && !compact && (
        <div className={s.threadLoading} data-loading aria-hidden="true" />
      )}
      {position && (!compact || showThread) && (
        <Thread
          tiles={tiles}
          position={position}
          current={match.id}
          href={href}
          liveByMatch={liveByMatch}
          now={now}
          inplayModel={f.manifest?.inplayModel}
        />
      )}
      {renderBanner?.(picker, finalPenalties)}
      {open && position && (
        <Picker
          title={`${name} · ${season}`}
          logo={logo}
          groups={groups}
          current={match.id}
          currentGroup={position.group}
          href={href}
          onClose={() => setOpen(false)}
          liveByMatch={liveByMatch}
          now={now}
        />
      )}
    </div>
  );
}
