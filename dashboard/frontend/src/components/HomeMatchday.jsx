"use client";
import Link from "next/link";
import React, {
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import Icon from "./Icon.jsx";
import Apart from "./Apart.jsx";
import { codeOf, part } from "../services/part-code.js";
import { PhoneFoldToggle } from "./PhoneFold.jsx";
import { Media, Segments } from "./UI.jsx";
import NationalFlag from "./NationalFlag.jsx";
import { nationalTeamLabel } from "../services/national-flags.js";
import { Term } from "./Hint.jsx";
import { ANY_SCORE, LiveFirstPlace, LiveFirstScript } from "./LiveFirst.jsx";
import { useFootballData } from "../hooks/FootballContext.jsx";
import useCrestColours from "../hooks/useCrestColours.js";
import useLiveMatch from "../hooks/useLiveMatch.js";
import { json, useResource } from "../services/resources.js";
import { matchGrade10 } from "../services/grades.js";
import { number } from "../services/format.js";
import { formatClock, useVisitorTimeZone } from "../i18n/formatters.js";
import { liveTickState } from "../services/match-live.js";
import { liveForecast } from "../services/forecasts.js";
import {
  shotTrajectorySvgD,
  shotTrajectoryTagKeys,
} from "../services/match-shots.js";
import {
  internationalLabel,
  leagueOf,
  matchDay,
  preferredOverallTables,
  shortCompetition,
  halfTimeScore,
  homeShotReview,
  weekPeriodLabel,
  scoreboardTicker,
  tickForecast,
} from "../services/home-insights.js";
import {
  shotMinute,
  shotValue,
  shotLabel,
  ChartTip,
  fixtureHref,
  clubLabel,
  Kicker,
  lastName,
  matchHref,
  openPerformance,
  ordinal,
  shortDay,
} from "./HomeCommon.jsx";
import { useI18n } from "../i18n/I18nProvider.jsx";
import { localizeCountry } from "../i18n/countries.js";

const loadShotLog = codeOf(() => import("./HomeShotLog.jsx"));
const ShotLog = part(loadShotLog);

/**
 * Opens the strip on its anchor (the first tick not finished): up to two ticks before it stay in view, or their day's
 * label when the first of them opens its day, fewer when the anchor would not fit. Plain DOM and self-contained: its
 * source is also the inline script the server's HTML runs right after the nav (no jump at hydration). Returns the
 * left edge chosen, null without an anchor; the value set is kept on the element (not an attribute).
 */
export function anchorTicker(nav) {
  var kids = nav.children,
    ticks = [],
    at = -1,
    i;
  for (i = 0; i < kids.length; i++)
    if (kids[i].classList.contains("home-tick")) {
      if (kids[i].hasAttribute("data-ticker-anchor")) at = ticks.length;
      ticks.push(kids[i]);
    }
  if (at < 0) return null;
  var origin = kids[0].offsetLeft,
    anchor = ticks[at],
    right = anchor.offsetLeft + anchor.offsetWidth - origin;
  var start = function (el) {
    var before = el.previousElementSibling;
    return (
      (before && before.classList.contains("home-ticker-day") ? before : el)
        .offsetLeft - origin
    );
  };
  var left = start(anchor);
  for (var k = Math.min(2, at); k > 0; k--)
    if (right - start(ticks[at - k]) <= nav.clientWidth) {
      left = start(ticks[at - k]);
      break;
    }
  if (nav.scrollLeft !== left) nav.scrollLeft = left;
  nav.__vegaTickerLeft = nav.scrollLeft;
  return left;
}
// Self-contained like anchorTicker. The document may still be streaming
// inside a hidden boundary. Wait until the strip has a measured width, after
// layout but before paint, instead of forcing layout from the parser.
function watchTicker(nav, anchor) {
  function stop() {
    observer.disconnect();
    clearTimeout(timer);
    nav.__vegaTickerPending = false;
  }
  function place() {
    stop();
    if (!nav.scrollLeft) anchor(nav);
  }
  function ready() {
    return !nav.closest("[hidden]") && nav.clientWidth;
  }
  var observer, timer;
  if (typeof ResizeObserver === "function") {
    observer = new ResizeObserver(function (entries) {
      if (entries[0].contentRect.width > 0) {
        nav.__vegaTickerWidth = entries[0].contentRect.width;
        place();
      }
    });
  } else {
    if (ready()) return anchor(nav);
    observer = new MutationObserver(function () {
      if (ready()) place();
    });
  }
  nav.__vegaTickerPending = true;
  timer = setTimeout(stop, 30_000);
  if (typeof ResizeObserver === "function") observer.observe(nav);
  else observer.observe(document, { childList: true, subtree: true });
}
const ANCHOR_SCRIPT = `(${watchTicker})(document.currentScript.parentNode.previousElementSibling,${anchorTicker})`;

/**
 * The strip (doc "Accueil", « Le bandeau »; home-insights.js, scoreboardTicker). Results only: the week's scores,
 * newest day first, the national teams' first, then the clubs' (favourites, the visitor's country as `priority`
 * says, weight). With matches in play or to come (`upcoming`, at `now`): time flows left to right, and the strip
 * opens on the first match not finished. A club opens its page, the score or the kick-off opens the match; a
 * national side opens its nation's page.
 */
export function HomeTicker({
  results,
  internationals = [],
  ranks,
  competitions,
  period,
  localLeagues = null,
  priority,
  favourites = null,
  upcoming = null,
  now,
}) {
  const { days, anchor, ahead } = scoreboardTicker(
    results,
    internationals,
    ranks,
    {
      leagues: localLeagues,
      priority,
      favourites,
      upcoming,
      now,
    },
  );
  if (!days.length) return null;
  // Hydrate the long strip independently. Reserve its space only for
  // nonempty weeks if React streams the featured cards first.
  return (
    <React.Suspense
      fallback={<div className="ticker-controls" aria-hidden="true" />}
    >
      <WeekStrip
        days={days}
        anchor={anchor}
        ahead={ahead}
        competitions={competitions}
        period={period}
        now={now}
      />
    </React.Suspense>
  );
}

function WeekStrip({ days, anchor, ahead, competitions, period, now }) {
  const f = useFootballData();
  const { lang, t } = useI18n();
  const ref = useRef(null);
  // The initial HTML may have been positioned on a wider screen. Reuse
  // its position until the anchor or width changes, unless the visitor moved it.
  const previousAnchor = useRef(anchor);
  useLayoutEffect(() => {
    const nav = ref.current;
    let changed = previousAnchor.current !== anchor;
    previousAnchor.current = anchor;
    if (!nav || !anchor) return;
    // On a wider screen the browser clamps scrollLeft to the new end of
    // the strip. Only a move away from that reachable position is a choice.
    let moved = false;
    const rememberScroll = () => {
      if (nav.__vegaTickerPending || moved) return;
      const end = nav.scrollWidth - nav.clientWidth;
      const expected = Math.min(nav.__vegaTickerLeft ?? 0, end);
      if (Math.abs(nav.scrollLeft - expected) > 1) moved = true;
    };
    const position = () => {
      rememberScroll();
      if (!nav.__vegaTickerPending && !moved) anchorTicker(nav);
    };
    if (typeof ResizeObserver === "undefined") {
      position();
      return;
    }
    const observer = new ResizeObserver(([entry]) => {
      const width = entry.contentRect.width;
      if (!width || (!changed && width === nav.__vegaTickerWidth)) return;
      changed = false;
      nav.__vegaTickerWidth = width;
      position();
    });
    nav.addEventListener("scroll", rememberScroll);
    observer.observe(nav);
    return () => {
      nav.removeEventListener("scroll", rememberScroll);
      observer.disconnect();
    };
  }, [anchor]);
  // A phone browser may fetch lazy images several screens down a horizontal
  // strip. Scale the look-ahead to the visible row, including after a rotation.
  const ids = days.flatMap(({ matches }) => matches.map((match) => match.id));
  // Moving a match to another day remounts its card, even when the IDs stay
  // in the same order. A scheduled match becoming a result also swaps nodes.
  const order = days
    .map(({ day, matches }) =>
      [
        day,
        ...matches.map((m) => (m.tick ? "+" : m.national ? "*" : "-") + m.id),
      ].join(),
    )
    .join("|");
  useLayoutEffect(() => {
    const nav = ref.current;
    if (!nav) return;
    const pending = nav.querySelectorAll("[data-later]:not([data-nearby])");
    const reveal = (card) => {
      card.dataset.nearby = "";
      card.__vegaShowCrests?.(true);
    };
    if (typeof IntersectionObserver === "undefined") {
      pending.forEach(reveal);
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        for (const { target, isIntersecting } of entries) {
          if (!isIntersecting) continue;
          reveal(target);
          observer.unobserve(target);
        }
      },
      { root: nav, rootMargin: "0px 15%" },
    );
    nav.dataset.watch = "";
    pending.forEach((el) => observer.observe(el));
    return () => {
      observer.disconnect();
      delete nav.dataset.watch;
    };
  }, [order, anchor]);
  // The strip opens up to two matches before the anchor. Keep those crests in the HTML.
  const start = Math.max(0, ids.indexOf(anchor) - 2);
  const positions = new Map(ids.map((id, i) => [id, i]));
  // A phone's width holds one match before the anchor, the anchor and the next one's edge: the others' crests are off it.
  const shown = Math.max(0, ids.indexOf(anchor) - 1);
  const imagesOf = (id) => {
    const i = positions.get(id);
    return {
      deferImages: i < start || i >= start + 10,
      imagesLater:
        i >= start + 8 ? "edge" : (i < shown || i > shown + 2) && "phone",
    };
  };
  const range = `${period ? weekPeriodLabel(period, lang) : t("home.tickerOfWeek")}${period?.current === false ? t("common.archivesSuffix") : ""}`;
  return (
    <>
      <div className="ticker-controls">
        {[-1, 1].map((step) => (
          <button
            type="button"
            key={step}
            aria-label={t(step < 0 ? "ui.previous" : "ui.next")}
            onClick={() =>
              ref.current?.scrollBy({
                left: step * Math.max(212, ref.current.clientWidth * 0.76),
                behavior: "smooth",
              })
            }
          >
            {step < 0 ? <Icon name="left" /> : <Icon name="right" />}
          </button>
        ))}
      </div>
      <nav
        ref={ref}
        className="home-ticker"
        aria-label={
          ahead
            ? t("home.tickerResultsAndUpcoming", { range })
            : t("home.tickerResults", { range })
        }
      >
        {days.map(({ day, matches }) => (
          <React.Fragment key={day}>
            <span className="home-ticker-day">{shortDay(day, lang)}</span>
            {matches.map((m) =>
              m.tick ? (
                <ComingTick
                  key={m.id}
                  match={m}
                  {...imagesOf(m.id)}
                  competitions={competitions}
                  f={f}
                  anchor={m.id === anchor}
                  now={now}
                />
              ) : m.national ? (
                <NationalTick key={m.id} match={m} />
              ) : (
                <ClubTick
                  key={m.id}
                  match={m}
                  {...imagesOf(m.id)}
                  competitions={competitions}
                  f={f}
                />
              ),
            )}
          </React.Fragment>
        ))}
      </nav>
      {anchor && (
        // A script React renders itself is never run on the client and logs an error: the server's HTML carries
        // it, a client render only sets innerHTML (not run), and the layout effect above does the work.
        <div
          hidden
          suppressHydrationWarning
          dangerouslySetInnerHTML={{
            __html: `<script>${ANCHOR_SCRIPT}</script>`,
          }}
        />
      )}
      <LiveFirstScript
        kickoffs={days.flatMap(({ matches }) =>
          matches.filter((m) => m.tick).map((m) => m.time),
        )}
      />
    </>
  );
}

// The strip already observes each match. Let that same observation mount
// both distant badges instead of attaching a second observer to each image.
function usePendingCrests(defer) {
  const [near, show] = useState(false);
  const attach = React.useCallback((card) => {
    if (!card) return;
    if (card.hasAttribute("data-nearby")) {
      show(true);
      return;
    }
    card.__vegaShowCrests = show;
    return () => {
      delete card.__vegaShowCrests;
    };
  }, []);
  return defer && !near ? attach : null;
}

/**
 * A match to come or in play, in a result's box: the competition, the draw probability when known, and either the
 * kick-off (the visitor's hour, as the calendar) or the live clock / status from `useLiveMatch` when `m.tick === "live"`.
 * Each team row carries its win probability inline on the right (before any live score, matching played results'
 * inline xG) so every card in the strip shares the same compact three-line height with zero bottom gap.
 */
function ComingTick({
  match: m,
  competitions,
  f,
  anchor,
  now,
  deferImages,
  imagesLater,
}) {
  const { t, locale } = useI18n();
  const pending = usePendingCrests(deferImages);
  const timeZone = useVisitorTimeZone();
  const { fixture } = m,
    live = m.tick === "live",
    liveData = useLiveMatch(fixture.id, live, { scoreOnly: true }),
    coreSuspendedFallback =
      fixture.status === "suspended" &&
      (!liveData || liveData.status === "scheduled"),
    tickLive = coreSuspendedFallback
      ? {
          tone: "pause",
          showDot: true,
          clock: t("calendar.suspended"),
          scores:
            Number.isFinite(fixture.score_home) &&
            Number.isFinite(fixture.score_away)
              ? [fixture.score_home, fixture.score_away]
              : null,
          isOver: false,
        }
      : liveTickState(liveData, {
          isLive: live,
          kickoffText:
            live || !Number.isFinite(m.time)
              ? ""
              : formatClock(m.time, locale, timeZone),
          t,
          now,
        }),
    home = fixture.home_team || {},
    away = fixture.away_team || {},
    competition = competitions.get(leagueOf(fixture)),
    compLabel = shortCompetition(
      leagueOf(fixture),
      competition?.name || fixture.league?.name,
    ),
    rawForecast = m?.forecast || m?.fixture?.forecast,
    rawRates = m?.rates || m?.fixture?.rates,
    computedLiveForecast =
      live && tickLive.tone !== "over"
        ? liveForecast(
            rawForecast,
            rawRates,
            liveData,
            f.manifest?.inplayModel,
            { now },
          )
        : null,
    // GH #409 (BH-02 / Fable #6): when the live in-play model is active and a live score is already displayed
    // (e.g. 3–0), never show stale static pre-match shares beside it; keep F1 pre-match odds only before scores arrive.
    activeForecast = live
      ? tickLive.tone === "over"
        ? null
        : f.manifest?.inplayModel && tickLive.scores
          ? computedLiveForecast?.isLive
            ? computedLiveForecast
            : null
          : computedLiveForecast
      : rawForecast,
    odds = activeForecast ? tickForecast({ forecast: activeForecast }) : null,
    isLiveOdds = Boolean(activeForecast?.isLive),
    // As the matches lists: upcoming matches open on « À venir », live/in-play ticks open directly on the match view.
    href =
      live || fixture.status === "in_play" || fixture.status === "suspended"
        ? matchHref(f, {
            id: fixture.id,
            leagueId: fixture.league?.id,
            season: fixture.season,
          })
        : fixtureHref(f, fixture),
    oddsAriaLabel = odds
      ? t(isLiveOdds ? "home.liveForecastAria" : "home.preMatchForecastAria", {
          home: home.name,
          homePct: odds.home,
          drawPct: odds.draw,
          away: away.name,
          awayPct: odds.away,
        })
      : null,
    draw = odds ? `${t("filters.result.draw")} ${odds.draw} %` : "",
    matchName = t("home.viewMatchAria", { home: home.name, away: away.name }),
    liveLabel =
      live && tickLive.tone === "live" && tickLive.clock !== t("common.live")
        ? t("common.live")
        : "",
    purpose = [liveLabel, oddsAriaLabel || matchName]
      .filter(Boolean)
      .join(" · ");
  return (
    <div
      className="home-tick"
      ref={pending}
      data-tick={live ? "live" : "upcoming"}
      data-later={imagesLater || undefined}
      data-live-tone={tickLive.tone || undefined}
      data-ticker-anchor={anchor ? "" : undefined}
    >
      <Link className="home-tick-top" href={href} prefetch={false}>
        <span>{compLabel}</span>{" "}
        {odds && <small className="home-tick-draw">{draw}</small>}{" "}
        {/* The page is kept: opened later, the match has started or is over. */}
        {!tickLive.scores && !tickLive.isOver && (
          <>
            {(!live || oddsAriaLabel) && (
              <LiveFirstPlace
                className="home-tick-live"
                id={fixture.id}
                data-tone="live"
              >
                <i className="home-tick-dot" aria-hidden="true" />
                <span>{t("common.live")}</span>{" "}
                <span className="sr-only">{matchName}</span>
              </LiveFirstPlace>
            )}
            <LiveFirstPlace id={fixture.id} when="final provisional">
              {t("common.finished")}
              <span className="sr-only"> {matchName}</span>
            </LiveFirstPlace>
          </>
        )}
        {tickLive.tone ? (
          <span className="home-tick-live" data-tone={tickLive.tone}>
            {tickLive.showDot && (
              <i className="home-tick-dot" aria-hidden="true" />
            )}
            <span>{tickLive.clock}</span>
          </span>
        ) : (
          <span>{tickLive.clock}</span>
        )}{" "}
        {/* The early score hides the hour and this forecast together. */}
        <span className="sr-only">{purpose}</span>
      </Link>
      {[home, away].map((team, i) => {
        const score = tickLive.scores ? tickLive.scores[i] : null,
          other = tickLive.scores ? tickLive.scores[1 - i] : null,
          penScore = tickLive.penalties ? tickLive.penalties[i] : null,
          penOther = tickLive.penalties ? tickLive.penalties[1 - i] : null,
          prob = odds ? (i === 0 ? odds.home : odds.away) : null,
          lost =
            tickLive.isOver &&
            score !== null &&
            other !== null &&
            (score < other ||
              (score === other &&
                penScore !== null &&
                penOther !== null &&
                penScore < penOther));
        return (
          <div key={i} className={`home-tick-team${lost ? " is-lost" : ""}`}>
            <Link
              className="home-tick-club"
              href={f.href("/clubs/", { id: team.id })}
              prefetch={false}
            >
              <Media
                defer={pending && "parent"}
                afterCode={imagesLater && "phone"}
                name={team.name}
                url={team.image_url}
                className="crest home-crest-xs"
              />
              <span title={team.name}>{clubLabel(team.name)}</span>
            </Link>
            {prob !== null && (
              <small
                className="home-tick-prob"
                data-side={i === 0 ? "home" : "away"}
              >
                {`${prob} %`}
              </small>
            )}
            {score !== null ? (
              <b>{penScore !== null ? `${score} (${penScore})` : score}</b>
            ) : (
              <LiveFirstPlace
                as="b"
                id={fixture.id}
                side={i === 0 ? "home" : "away"}
                when={ANY_SCORE}
              />
            )}
          </div>
        );
      })}
    </div>
  );
}

/** A national teams' result: the flags, the names, the tournament; no expected goals. */
function NationalTick({ match: m }) {
  const f = useFootballData();
  const { lang, t } = useI18n();
  return (
    <div className="home-tick">
      <div className="home-tick-top">
        <span title={internationalLabel(m.tournament)}>
          {internationalLabel(m.tournament)}
        </span>
        <span>{t("common.finished")}</span>
      </div>
      {[m.home, m.away].map((team, i) => {
        const other = i ? m.home : m.away,
          className = `home-tick-team${team.score < other.score ? " is-lost" : ""}`,
          body = (
            <>
              <NationalFlag name={team.name} season={m.date.slice(0, 4)} />
              <span>{localizeCountry(nationalTeamLabel(team.name), lang)}</span>
              <b>{team.score}</b>
            </>
          );
        return team.page ? (
          <Link
            key={i}
            className={className}
            href={f.href("/nations/", { id: team.id })}
            prefetch={false}
          >
            {body}
          </Link>
        ) : (
          <div key={i} className={className}>
            {body}
          </div>
        );
      })}
    </div>
  );
}

function ClubTick({ match: m, competitions, f, deferImages, imagesLater }) {
  const { t } = useI18n();
  const pending = usePendingCrests(deferImages);
  const hx = Number.isFinite(m.home.xg) ? m.home.xg : null,
    ax = Number.isFinite(m.away.xg) ? m.away.xg : null,
    hasXg = hx != null && ax != null && hx + ax > 0,
    competition = competitions.get(leagueOf(m)),
    label = shortCompetition(leagueOf(m), competition?.name || m.league),
    href = matchHref(f, m);
  return (
    <div
      className="home-tick"
      ref={pending}
      data-tick="result"
      data-later={imagesLater || undefined}
    >
      <Link
        className="home-tick-top"
        href={href}
        prefetch={false}
        aria-label={`${label} ${t("common.finished")} · ${t(
          "home.viewMatchAria",
          {
            home: m.home.name,
            away: m.away.name,
          },
        )}`}
      >
        <span>{label}</span> <span>{t("common.finished")}</span>
      </Link>
      {[m.home, m.away].map((team, i) => {
        const other = i ? m.home : m.away,
          xg = i ? ax : hx;
        return (
          <div
            key={i}
            className={`home-tick-team${team.score < other.score ? " is-lost" : ""}`}
          >
            <Link
              className="home-tick-club"
              href={f.href("/clubs/", { id: team.id })}
              prefetch={false}
            >
              <Media
                defer={pending && "parent"}
                afterCode={imagesLater && "phone"}
                name={team.name}
                url={team.imageUrl}
                className="crest home-crest-xs"
              />
              <span title={team.name}>{clubLabel(team.name)}</span>
            </Link>
            {hasXg && (
              <small className="home-tick-xg">{number(xg, 2)} xG</small>
            )}
            <b>{team.score}</b>
          </div>
        );
      })}
    </div>
  );
}

function renderBoldToken(text, placeholder, boldValue) {
  const parts = String(text).split(placeholder);
  if (parts.length < 2) return text;
  return (
    <>
      {parts[0]}
      <b>{boldValue}</b>
      {parts.slice(1).join(boldValue)}
    </>
  );
}

const W = 560,
  H = 215,
  P = { l: 30, r: 12, t: 18, b: 22 };
/** Expected goals over the match; hovering follows the minute and the nearest shot. */
function XgRace({ match, timeline, active, onActive, onPin, visible }) {
  const { t } = useI18n();
  const id = useId().replace(/:/g, "");
  const [hover, setHover] = useState(null);
  const { lines, total, goals, events, end } = timeline;
  const top = Math.max(1, total.home, total.away) * 1.15;
  const X = (m) => P.l + (m / end) * (W - P.l - P.r),
    Y = (v) => H - P.b - (v / top) * (H - P.t - P.b);
  const path = (pts) =>
    pts
      .map(
        (p, i) => `${i ? "L" : "M"}${X(p[0]).toFixed(1)},${Y(p[1]).toFixed(1)}`,
      )
      .join("");
  const area = (pts) =>
    `${path(pts)}L${X(end).toFixed(1)},${Y(0)}L${X(0)},${Y(0)}Z`;
  const ticks = [0, 1, 2, 3, 4, 5, 6].filter((v) => v <= top);
  const valueAt = (side, minute) => {
    let value = 0;
    for (const [m, v] of lines[side]) if (m <= minute) value = v;
    return value;
  };
  const shownAt = (side) =>
    shown.shot?.sofar?.[side] ?? valueAt(side, shown.minute);
  const available = new Set(visible.map((s) => s.id));
  const choices = events.filter((e) => available.has(e.id));
  const selected = choices.findIndex((e) => e.id === active);
  const position = Math.max(0, selected);
  const current = choices[position];
  function seek(event) {
    const target = {
      Home: 0,
      End: choices.length - 1,
      ArrowRight: position + 1,
      ArrowLeft: position - 1,
      ArrowUp: position + 1,
      ArrowDown: position - 1,
    }[event.key];
    if (target == null || !choices.length) return;
    event.preventDefault();
    setHover(null);
    onPin(choices[Math.min(choices.length - 1, Math.max(0, target))].id);
  }
  function locate(event, commit = false) {
    const rect = event.currentTarget.getBoundingClientRect(),
      vx = ((event.clientX - rect.left) / rect.width) * W,
      minute = Math.max(0, Math.min(end, ((vx - P.l) / (W - P.l - P.r)) * end));
    const vy = ((event.clientY - rect.top) / rect.height) * H;
    // Simultaneous shots have the same x coordinate. Resolve ties by height.
    const distance = (shot) =>
      Math.hypot(X(shot.minute) - vx, (Y(shot.total) - vy) * 0.14);
    const near = choices.reduce(
      (best, e) =>
        (commit || Math.abs(e.minute - minute) <= 2.5) &&
        (!best || distance(e) < distance(best))
          ? e
          : best,
      null,
    );
    if (commit) {
      setHover(null);
      // Outside the plot the two margins act like Home and End. Inside it,
      // keep resolving simultaneous shots by their height on the two curves.
      const picked =
        vx < P.l ? choices[0] : vx > W - P.r ? choices.at(-1) : near;
      if (picked) onPin(picked.id);
      return;
    }
    setHover({ minute: near?.minute ?? Math.round(minute), shot: near });
    onActive(near?.id || null);
  }
  const shown =
    hover || (selected >= 0 ? { minute: current.minute, shot: current } : null);
  const goalOf = (shot) => goals.find((g) => g.shotId && g.shotId === shot?.id);
  return (
    <div className="home-viz">
      <svg
        className="home-xg-race"
        viewBox={`0 0 ${W} ${H}`}
        preserveAspectRatio="none"
        role={current ? "slider" : "img"}
        tabIndex={current ? 0 : undefined}
        aria-valuemin={current ? 1 : undefined}
        aria-valuemax={current ? choices.length : undefined}
        aria-valuenow={current ? position + 1 : undefined}
        aria-valuetext={current ? shotLabel(current) : undefined}
        onKeyDown={seek}
        onClick={(event) => locate(event, true)}
        aria-label={t("home.cumXgAria", {
          home: match.home.name,
          homeXg: number(total.home, 2),
          away: match.away.name,
          awayXg: number(total.away, 2),
        })}
        onPointerMove={(event) => {
          if (event.pointerType !== "touch") locate(event);
        }}
        onPointerLeave={() => {
          setHover(null);
          onActive(null);
        }}
      >
        <defs>
          <linearGradient id={`${id}h`} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stopColor="var(--home)" stopOpacity=".3" />
            <stop offset="1" stopColor="var(--home)" stopOpacity="0" />
          </linearGradient>
          <linearGradient id={`${id}a`} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stopColor="var(--away)" stopOpacity=".24" />
            <stop offset="1" stopColor="var(--away)" stopOpacity="0" />
          </linearGradient>
        </defs>
        <rect x="0" y="0" width={W} height={H} fill="transparent" />
        {ticks.map((v) => (
          <g key={v}>
            <line
              x1={P.l}
              x2={W - P.r}
              y1={Y(v)}
              y2={Y(v)}
              className="home-grid"
            />
            <text
              x={P.l - 8}
              y={Y(v) + 3.5}
              textAnchor="end"
              className="home-axis"
            >
              {v}
            </text>
          </g>
        ))}
        {[0, 15, 30, 45, 60, 75, 90].map((m) => (
          <text
            key={m}
            x={X(m)}
            y={H - 6}
            textAnchor="middle"
            className="home-axis"
          >
            {m === 45 ? t("common.halfTime") : `${m}′`}
          </text>
        ))}
        <line
          x1={X(45)}
          x2={X(45)}
          y1={P.t}
          y2={H - P.b}
          stroke="var(--border-strong)"
          strokeDasharray="2 3"
        />
        <path d={area(lines.home)} fill={`url(#${id}h)`} />
        <path d={area(lines.away)} fill={`url(#${id}a)`} />
        <path
          d={path(lines.home)}
          className="home-line"
          stroke="var(--home)"
          fill="none"
          strokeWidth="2"
        />
        <path
          d={path(lines.away)}
          className="home-line"
          stroke="var(--away)"
          fill="none"
          strokeWidth="2"
        />
        {events.map((e) => (
          <circle
            key={e.id || e.minute + e.side}
            data-shot={e.id}
            cx={X(e.minute)}
            cy={Y(e.total)}
            r={e.id === shown?.shot?.id ? 4 : 2}
            fill="var(--bg)"
            stroke={`var(--${e.side})`}
            strokeWidth="1.5"
            opacity=".55"
            pointerEvents="none"
          />
        ))}
        {shown && (
          <line
            x1={X(shown.minute)}
            x2={X(shown.minute)}
            y1={P.t}
            y2={H - P.b}
            className="home-guide"
          />
        )}
        {shown?.shot && !hover && (
          <g
            className="home-minute"
            transform={`translate(${Math.min(W - 20, X(shown.minute))},0)`}
          >
            <rect
              x="-18"
              y="0"
              width="36"
              height="16"
              rx="4"
              fill="var(--overview-line)"
            />
            <text
              textAnchor="middle"
              y="12"
              fontSize="11"
              fill="var(--ink-strong)"
            >
              {shotMinute(shown.shot)}
            </text>
          </g>
        )}
        {goals.map((g, i) => {
          const x = X(g.minute),
            y = Y(g.xg);
          return (
            <g key={i}>
              {g.shotId && g.shotId === shown?.shot?.id && (
                <circle
                  cx={x}
                  cy={y}
                  r={8}
                  fill="none"
                  stroke="var(--ink-strong)"
                  strokeWidth={1}
                />
              )}
              <circle
                cx={x}
                cy={y}
                r={g.shotId && g.shotId === shown?.shot?.id ? 5.7 : 4.3}
                stroke="var(--surface)"
                fill={`var(--${g.side})`}
                strokeWidth="1.6"
              />
              <title>{`${g.player} ${shotMinute(g)}`}</title>
            </g>
          );
        })}
      </svg>
      {shown && hover && (
        <ChartTip
          x={(X(shown.minute) / W) * 100}
          y={
            (Y(
              shown.shot
                ? shown.shot.total
                : Math.max(
                    valueAt("home", shown.minute),
                    valueAt("away", shown.minute),
                  ),
            ) /
              H) *
            100
          }
        >
          <b>{shown.shot ? shotMinute(shown.shot) : `${shown.minute}′`}</b>
          <span className="home-tip-row">
            <i className="is-home" />
            {match.home.name}
            <b>{number(shownAt("home"), 2)} xG</b>
          </span>
          <span className="home-tip-row">
            <i className="is-away" />
            {match.away.name}
            <b>{number(shownAt("away"), 2)} xG</b>
          </span>
          {shown.shot && (
            <span className="home-tip-shot">
              {renderBoldToken(
                t("home.shotBy", {
                  kind: goalOf(shown.shot)
                    ? t("common.goal")
                    : t("common.shot"),
                  player: "\u0000",
                }),
                "\u0000",
                shown.shot.player,
              )}{" "}
              · {number(shown.shot.xg, 2)} xG · {shown.shot.outcome}
            </span>
          )}
        </ChartTip>
      )}
    </div>
  );
}

/** The pitch and chart share the event pinned in the shot reader. */
function ShotMap({ points, active, onActive, onPin, hover }) {
  const { t } = useI18n();

  const radius = (s) =>
    Math.min(3.6, 1.1 + Math.sqrt(Math.max(0, s.xg ?? 0)) * 3.2);
  const shown = points.find((s) => s.id && s.id === active);
  return (
    <div className="home-viz">
      <svg
        className="home-shot-map"
        viewBox="-1 -1 107 70"
        role="group"
        aria-label={t("home.shotMapAria", { count: points.length })}
        onPointerLeave={() => onActive(null)}
      >
        <g fill="none" strokeWidth=".35" stroke="light-dark(#a3bbb0, #475e58)">
          <rect x="0" y="0" width="105" height="68" />
          <line x1="52.5" y1="0" x2="52.5" y2="68" />
          <circle cx="52.5" cy="34" r="9.15" />
          <rect x="0" y="13.85" width="16.5" height="40.3" />
          <rect x="88.5" y="13.85" width="16.5" height="40.3" />
          <rect x="0" y="24.85" width="5.5" height="18.3" />
          <rect x="99.5" y="24.85" width="5.5" height="18.3" />
        </g>
        {shown && (
          <path
            key={shown.id}
            className="home-shot-path"
            data-curve={shown.curveLabel || "straight"}
            fill="none"
            stroke={`var(--${shown.side})`}
            strokeWidth={shown.goal ? 0.8 : 0.6}
            strokeDasharray={
              shown.isDeflected ? "0.9 0.9" : shown.goal ? undefined : "1.4 1"
            }
            strokeLinecap="round"
            opacity={shown.measured ? 1 : 0.45}
            pointerEvents="none"
            d={
              shown.trajectory
                ? shotTrajectorySvgD(shown.trajectory)
                : `M ${shown.x} ${shown.y} L ${shown.end ? shown.end[0] : shown.side === "home" ? 0 : 105} ${shown.end ? shown.end[1] : 34}`
            }
          />
        )}
        {points.map((s, i) => {
          const r = radius(s),
            on = s.id && s.id === active;
          return (
            <g
              key={s.id || i}
              className="home-shot-hit"
              data-shot={s.id}
              onPointerEnter={(event) => {
                if (event.pointerType !== "touch") onActive(s.id);
              }}
              onPointerLeave={() => onActive(null)}
              tabIndex={0}
              role="button"
              aria-label={shotLabel(s)}
              aria-pressed={Boolean(on)}
              onFocus={() => onActive(s.id)}
              onBlur={() => onActive(null)}
              onClick={() => onPin(s.id)}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  onPin(s.id);
                }
              }}
            >
              <circle
                cx={s.x}
                cy={s.y}
                r={Math.max(r, 2.6)}
                fill="transparent"
              />
              <circle
                cx={s.x}
                cy={s.y}
                r={on ? r + 0.8 : r}
                className={s.goal ? "is-goal" : undefined}
                stroke={on ? "var(--ink-strong)" : `var(--${s.side})`}
                strokeWidth={on ? 0.7 : 0.4}
                fill={`var(--${s.side})`}
                fillOpacity={s.goal ? (on ? 1 : 0.95) : on ? 0.35 : 0}
                opacity={on || s.goal ? 1 : 0.8}
              />
            </g>
          );
        })}
        {shown && (
          <circle
            cx={shown.x}
            cy={shown.y}
            r={radius(shown) + 1.4}
            fill="none"
            stroke="var(--ink-strong)"
            strokeWidth="0.35"
            pointerEvents="none"
          />
        )}
      </svg>
      {shown && hover && (
        <ChartTip
          x={((shown.x + 1) / 107) * 100}
          y={((shown.y + 1) / 70) * 100}
        >
          <b>{shown.player}</b>
          <span>
            {shotMinute(shown)} · {shotValue(shown)} xG
            {shown.body ? ` · ${shown.body}` : ""}
            {shown.height != null
              ? ` · ${t("home.shotHeight", { height: number(shown.height, 1) })}`
              : ""}
          </span>
          <span>
            {shown.situation ? `${shown.situation} · ` : ""}
            {shotTrajectoryTagKeys(shown).map((key) => `${t(key)} · `)}
            <b>{shown.outcome}</b>
          </span>
        </ChartTip>
      )}
    </div>
  );
}

function StatBar({ label, term, home, away, format = (v) => number(v) }) {
  if (!Number.isFinite(home) || !Number.isFinite(away)) return null;
  const total = home + away || 1;
  return (
    <div className="home-stat-bar">
      <b>{format(home)}</b>
      <span className="home-stat-track is-home">
        <i style={{ width: `${(home / total) * 100}%` }} />
      </span>
      <span>
        <Term label={term}>{label}</Term>
      </span>
      <span className="home-stat-track is-away">
        <i style={{ width: `${(away / total) * 100}%` }} />
      </span>
      <b>{format(away)}</b>
    </div>
  );
}
function verdict(match, t) {
  const h = match.home,
    a = match.away;
  if (!Number.isFinite(h.xg) || !Number.isFinite(a.xg)) return null;
  const leader = h.xg > a.xg ? h : a,
    other = leader === h ? a : h,
    gap = Math.abs(h.xg - a.xg);
  if (gap >= 1.2 && leader.score <= other.score) {
    const key =
      leader.score === other.score
        ? "home.verdictUpsetDraw"
        : "home.verdictUpsetLoss";
    return renderBoldToken(
      t(key, {
        leader: "\u0000",
        leaderXg: number(leader.xg, 1),
        otherXg: number(other.xg, 1),
      }),
      "\u0000",
      leader.name,
    );
  }
  if (gap >= 1.2) {
    return renderBoldToken(
      t("home.verdictDominated", {
        leader: "\u0000",
        leaderXg: number(leader.xg, 1),
        otherXg: number(other.xg, 1),
      }),
      "\u0000",
      leader.name,
    );
  }
  return t("home.verdictBalanced", {
    homeXg: number(h.xg, 1),
    awayXg: number(a.xg, 1),
  });
}

function ShotReader({ chosen, match, onPlayer, onStep, onLog }) {
  const { t } = useI18n();
  return (
    <div className="match-shot-reader" data-shot={chosen.id}>
      {[-1, 1].map((step) => (
        <button
          key={step}
          type="button"
          data-step={step}
          onClick={() => onStep(step)}
          aria-label={t(step < 0 ? "ui.previous" : "ui.next")}
        >
          <Icon name={step < 0 ? "left" : "right"} />
        </button>
      ))}
      <div aria-live="polite" aria-atomic="true">
        <b>{shotMinute(chosen)}</b>
        <Media
          kind="club"
          url={match[chosen.side].imageUrl}
          name={match[chosen.side].name}
          size={16}
        />
        <button type="button" disabled={!chosen.playerId} onClick={onPlayer}>
          {chosen.player || "—"}
        </button>
        <span>{chosen.outcome}</span>
        {chosen.score && <b className="home-event-score">{chosen.score}</b>}
        {chosen.body && <span className="home-shot-body">{chosen.body}</span>}
        <strong>{shotValue(chosen)} xG</strong>
      </div>
      <button
        type="button"
        className="home-log-button"
        aria-haspopup="dialog"
        aria-label={t("home.shotLog")}
        onClick={onLog}
      >
        <Icon name="report" />
        <span>{t("home.shotLog")}</span>
      </button>
    </div>
  );
}

/**
 * A team's place in the match's competition (FAILURE_MODES § 68): the served rank when it is that competition's, else
 * the competition's table for the match's season; never another competition's rank. Its own read, which does not draw
 * the match again.
 */
function ClubPlace({ id, match, served, name }) {
  const { lang } = useI18n(),
    { leagueId, season } = match,
    own = served && served.leagueId === leagueId,
    url =
      "/api/standings?" +
      new URLSearchParams({
        competition: leagueId || "",
        ...(season && { season: String(season) }),
      }),
    needsTable = Boolean(leagueId) && !own,
    { value, loading } = useResource(
      "home-competition-table:" + url,
      () => json(url),
      needsTable,
    ),
    place = own
      ? served.rank
      : preferredOverallTables(value?.tables)
          .map((table) => table.rows?.find((row) => row.id === id)?.position)
          .find(Number.isFinite);
  // The official table may be late or expired. Reserve the line only
  // while this competition is loading, without showing a stale position.
  if (place == null) {
    return needsTable && loading ? (
      <small aria-hidden="true">{"\u00a0"}</small>
    ) : null;
  }
  return (
    <small>
      {ordinal(place, lang)} · {shortCompetition(leagueId, name)}
    </small>
  );
}

/** The match of the week told by its data: score, expected goals over time, shots and key figures. */
export function MatchOfTheWeek({
  match,
  ranks,
  competition,
  bestPlayer,
  period,
}) {
  const f = useFootballData(),
    { lang, t, td } = useI18n(),
    h = match.home,
    a = match.away;
  const [hover, setActive] = useState(null);
  const [pin, setPin] = useState(null);
  const [shotFilter, setShotFilter] = useState("all");
  const [logOpen, setLogOpen] = useState(false);
  const { timeline, rows } = useMemo(
    () => homeShotReview(match, t, td),
    [match, t, td],
  );
  const goals = rows.filter((p) => p.goal);
  const goalsOnly = shotFilter === "goals" && goals.length > 0;
  const visible = goalsOnly ? goals : rows;
  const mapped = rows.filter(
    (s) => Number.isFinite(s.x) && Number.isFinite(s.y),
  );
  const points = goalsOnly ? mapped.filter((s) => s.goal) : mapped;
  const chosen =
    visible.find((p) => p.id && p.id === (hover || pin)) ||
    visible.find((p) => p.id === pin) ||
    visible.find((p) => p.goal) ||
    visible[0];
  const active = chosen?.id;
  const selectShot = (id) => {
    setActive(null);
    setPin(id);
  };
  const advance = (step) =>
    selectShot(
      visible[
        (visible.indexOf(chosen) + visible.length + step) % visible.length
      ].id,
    );
  // Each team in its crest's colour, as on the match page (FAILURE_MODES § 66).
  const teamColours = useCrestColours(h, a, { charts: false });
  const [statsOpen, setStatsOpen] = useState(true);
  const halfTime = halfTimeScore(rows);
  const scorers = (side) =>
    timeline.goals
      .filter((g) => g.side === side)
      .map((g, i) => (
        <React.Fragment key={i}>
          {i > 0 && " · "}
          <button
            type="button"
            className={`home-scorer${g.shotId && g.shotId === active ? " is-active" : ""}`}
            onPointerEnter={() => setActive(g.shotId || null)}
            onPointerLeave={() => setActive(null)}
            onFocus={() => setActive(g.shotId || null)}
            onBlur={() => setActive(null)}
            onClick={() =>
              g.shotId
                ? selectShot(g.shotId)
                : openPerformance(f, match.id, g.playerId)
            }
          >
            {lastName(g.player)} {shotMinute(g)}
            {g.ownGoal ? ` ${t("home.ownGoalAbbr")}` : g.penalty ? " (p)" : ""}
          </button>
        </React.Fragment>
      ));
  const team = (club, side) => (
    <div className={`home-score-team is-${side}`}>
      <Link
        className={`home-match-side is-${side}`}
        href={f.href("/clubs/", { id: club.id })}
        prefetch={false}
      >
        {/* Reuse the large marks' two requests, including their colour sampling mode. */}
        <Media
          name={club.name}
          url={club.imageUrl}
          className="crest home-crest-lg"
          sampleColours
          priority="low"
        />
        <span>
          <strong title={club.name}>{clubLabel(club.name)}</strong>
          <ClubPlace
            id={club.id}
            match={match}
            served={ranks.get(club.id)}
            name={competition?.name || match.league}
          />
        </span>
      </Link>
      <span className="home-goal-names">{scorers(side)}</span>
    </div>
  );
  const hasShots = timeline.events.length > 0;
  const text = verdict(match, t);
  return (
    <article
      className="card home-motw"
      style={teamColours}
      data-phone-fold={statsOpen ? "open" : "closed"}
    >
      <div className="home-motw-top">
        <Kicker>
          {t("home.motwKicker")}
          {period?.current === false && t("common.archivesSuffix")}
        </Kicker>
        <span
          className="home-meta"
          data-league={shortCompetition(match.leagueId)}
        >
          <Media
            name={competition?.name || match.league}
            url={competition?.imageUrl}
            className="crest home-crest-xs"
          />
          {competition?.name || match.league} ·{" "}
          {shortDay(matchDay(match), lang)}
        </span>
      </div>
      <div className="score-band">
        <div className="score-marks" aria-hidden="true">
          {[h, a].map((team) => (
            <Media
              key={team.id}
              name={team.name}
              url={team.imageUrl}
              kind="club"
              sampleColours
              priority
              initials={false}
            />
          ))}
        </div>
        <div className="home-score">
          {team(h, "home")}
          <div className="home-score-centre">
            <span>{t("home.fullTime")}</span>
            <Link
              prefetch={false}
              className="home-score-value"
              href={matchHref(f, match)}
              aria-label={`${h.score} – ${a.score} · ${t("home.viewMatchAria", { home: h.name, away: a.name })}`}
            >
              {h.score}
              <i>–</i>
              {a.score}
            </Link>
            {halfTime && (
              <span>
                {t("common.halfTime")} {halfTime}
              </span>
            )}
          </div>
          {team(a, "away")}
        </div>
      </div>
      <div className="home-motw-content">
        {hasShots && (
          <figure className="home-trace">
            <figcaption>
              <span>{t("home.cumXg")}</span>
              <span className="home-legend">
                <span>
                  <i className="is-home" />
                  {clubLabel(h.name)} <b>{number(timeline.total.home, 2)}</b>
                </span>
                <span>
                  <i className="is-away" />
                  {clubLabel(a.name)} <b>{number(timeline.total.away, 2)}</b>
                </span>
              </span>
            </figcaption>
            <XgRace
              match={match}
              timeline={timeline}
              visible={visible}
              onPin={selectShot}
              active={active}
              onActive={setActive}
            />
          </figure>
        )}
        {mapped.length > 0 && (
          <figure className="home-map">
            <figcaption>
              <span>{t("home.shotMap")}</span>
              {mapped.some((s) => s.goal) && (
                <Segments
                  label={t("home.shotMap")}
                  value={goalsOnly ? "goals" : "all"}
                  onChange={(value) => {
                    setShotFilter(value);
                    selectShot(null);
                  }}
                  items={[
                    ["all", `${t("ui.allMasculine")} · ${mapped.length}`],
                    ["goals", t("home.goals")],
                  ]}
                />
              )}
            </figcaption>
            <ShotMap
              points={points}
              active={active}
              hover={hover}
              onActive={setActive}
              onPin={selectShot}
            />
          </figure>
        )}
        {chosen && (
          <ShotReader
            chosen={chosen}
            match={match}
            onStep={advance}
            onPlayer={() => openPerformance(f, match.id, chosen.playerId)}
            onLog={() => setLogOpen(true)}
          />
        )}
        <PhoneFoldToggle
          open={statsOpen}
          onToggle={() => setStatsOpen((value) => !value)}
          label={t("home.matchDetailToggle")}
        />
        <div className="home-stat-bars phone-fold-part">
          <StatBar
            label={t("home.statPossession")}
            term="Possession"
            home={h.possession}
            away={a.possession}
            format={(v) => `${number(v)} %`}
          />
          <StatBar
            label={t("home.statShots")}
            term="Tirs"
            home={h.shots}
            away={a.shots}
          />
          <StatBar
            label={t("home.statShotsOnTarget")}
            term="Cadrés"
            home={h.shotsOnTarget}
            away={a.shotsOnTarget}
          />
          <StatBar
            label={t("home.teamXg")}
            term="xG"
            home={h.xg}
            away={a.xg}
            format={(v) => number(v, 2)}
          />
          {[
            ["big_chance", t("home.statBigChances"), "Grosses occasions"],
            ["duel_won", t("home.statDuelsWon"), "Duels gagnés"],
            ["corners", t("home.statCorners"), "Corners"],
            ["keeper_saves", t("home.statSaves"), "Arrêts"],
          ].map(([key, label, term]) => {
            const stat = match.stats?.find((s) => s.key === key);
            return stat ? (
              <StatBar
                key={key}
                label={label}
                term={term}
                home={stat.home}
                away={stat.away}
              />
            ) : null;
          })}
        </div>
        <div className="home-motw-actions">
          {text && <p className="home-verdict">{text}</p>}
          {bestPlayer && (
            <button
              type="button"
              className="home-motm"
              onClick={() => f.setPlayer(bestPlayer.id)}
            >
              <Media
                name={bestPlayer.name}
                url={bestPlayer.imageUrl}
                className="player-avatar"
                afterCode="phone"
              />
              <span>
                <small>{t("home.bestMatchGrade")}</small>
                <strong>{bestPlayer.name}</strong>
              </span>
              <b>{number(matchGrade10(bestPlayer.grade), 1)}</b>
            </button>
          )}
          <Link
            prefetch={false}
            className="button button-primary"
            href={matchHref(f, match)}
          >
            {t("home.fullMatchAnalysis")} <Icon name="arrow" />
          </Link>
        </div>
      </div>
      {logOpen && (
        <Apart code={loadShotLog} fallback={null}>
          <ShotLog
            match={match}
            rows={rows}
            timeline={timeline}
            selected={active}
            onClose={() => setLogOpen(false)}
            onPick={(shot) => {
              if (!shot.goal) setShotFilter("all");
              selectShot(shot.id);
              setLogOpen(false);
            }}
          />
        </Apart>
      )}
    </article>
  );
}

export function NumberOfTheWeek({ win, competition, period }) {
  const f = useFootballData();
  const { t } = useI18n();
  if (!win) return null;
  const m = win.match;
  return (
    <Link className="card home-number" href={matchHref(f, m)} prefetch={false}>
      <span className="home-number-value">{win.margin}</span>
      <span>
        <Kicker>
          {t("home.numberKicker")}
          {period?.current === false && t("common.archivesSuffix")}
        </Kicker>
        <span className="home-number-copy">
          <b>
            {clubLabel(m.home.name)} {m.home.score}–{m.away.score}{" "}
            {clubLabel(m.away.name)}
          </b>
          <small>
            {t("home.numberLargestWin").replace(/[.]$/, "")}
            {competition?.name && ` · ${competition.name}`}
          </small>
        </span>
      </span>
      <Icon name="chevron" />
    </Link>
  );
}
