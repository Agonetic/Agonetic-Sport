"use client";
import React, { useMemo, useState } from "react";
import Link from "next/link";
import { useI18n } from "../i18n/I18nProvider.jsx";
import { formatShortDate, useVisitorTimeZone } from "../i18n/formatters.js";
import useMatchSection from "../hooks/useMatchSection.js";
import useMatchPlayerStats from "../hooks/useMatchPlayerStats.js";
import { useFootballData } from "../hooks/FootballContext.jsx";
import { number } from "../services/format.js";
import { playerOf } from "../services/match-grades.js";
import { probabilityLines } from "../services/forecasts.js";
import {
  goalChanges,
  matchStory,
  reviewedGoalClocks,
  reviewShots,
  sentOff,
  withGoalDetails,
  shotWindow,
} from "../services/match-summary.js";
import { matchTimeline } from "../services/match-gaps.js";
import { shotPeriod, SHOOTOUT } from "../services/match-shots.js";
import { playerRows } from "../services/match-tabs.js";
import { Media } from "./UI.jsx";
import { normalizeShots } from "./MatchSections.jsx";
import { clubLabel } from "./HomeCommon.jsx";
import MatchShotMap from "./MatchShotMap.jsx";
import { Moment, scoringSide, minute } from "./MatchSummaryShots.jsx";
import { MatchReading } from "./MatchSummaryBoard.jsx";
import MatchSummaryTimeline from "./MatchSummaryTimeline.jsx";
import { MatchStory } from "./MatchSummaryTrends.jsx";
import { summaryStyles } from "./match-summary-styles.js";

const sides = ["home", "away"];
const show = (v, digits = 0) => (Number.isFinite(v) ? number(v, digits) : "—");

function reviewedInterval(match) {
  const score = match.halfTime;
  if (
    match.coverage?.notice === "result" &&
    Array.isArray(score) &&
    score.length === 2 &&
    score.every(
      (n, i) => Number.isInteger(n) && n >= 0 && n <= match[sides[i]].score,
    )
  )
    return score.join("–");
  return null;
}

export function useSummaryReview(match, enabled, showEvents) {
  const { t, td } = useI18n();
  const resource = useMatchSection(
    match,
    "shots",
    enabled && Boolean(match.summaryVersion),
  );
  const loadingShots = resource.loading && !!match.summaryVersion;
  const review = useMemo(() => {
    if (!enabled) return null;
    const shots = resource.data ? normalizeShots(resource.data) : [];
    return reviewShots(shots.length ? { ...match, shots } : match, t, td);
  }, [enabled, resource.data, match, t, td]);
  // A shoot-out or a list of misses alone cannot explain a scored goal.
  const bare = !review?.rows.length;
  const missingScore =
    enabled &&
    !!(match.home.score || match.away.score) &&
    !review.goals.at(-1)?.score;
  const needsEvents =
    enabled &&
    !loadingShots &&
    (bare ||
      missingScore ||
      review.goals.some(
        (g) => !g.period || (!g.ownGoal && !review.sources.get(g.id).situation),
      ));
  const events = useMatchSection(
    match,
    "events",
    needsEvents || (enabled && showEvents),
  );
  const players = useMatchPlayerStats(match, needsEvents);
  const reading = events.loading || players.loading;
  return useMemo(() => {
    if (!review) return null;
    const coverage = { loadingShots, events: events.data?.events };
    if (!needsEvents || (!bare && reading)) return { ...review, ...coverage };
    const timeline = reading
      ? null
      : matchTimeline(events.data?.events, match, playerRows(players.data));
    if (!bare)
      return {
        ...withGoalDetails(review, timeline, missingScore, t, td),
        ...coverage,
      };
    const archived =
      timeline && !timeline.rows.length ? match.archive?.goals : null;
    return {
      ...review,
      ...coverage,
      bare,
      archived,
      timeline,
      goals: timeline?.rows.filter((row) => row.kind === "goal") || [],
      halfTime: timeline?.halfTime ?? reviewedInterval(match),
    };
  }, [
    review,
    match,
    needsEvents,
    missingScore,
    loadingShots,
    bare,
    reading,
    events.data,
    players.data,
    t,
    td,
  ]);
}

function scorers(goals, side, td) {
  const groups = new Map();
  for (const goal of goals) {
    if (scoringSide(goal) !== side) continue;
    const key = goal.playerId || goal.player || goal.id;
    if (!groups.has(key))
      groups.set(key, {
        name: goal.archived ? goal.player : goal.player?.split(" ").at(-1),
        minutes: [],
      });
    groups
      .get(key)
      .minutes.push(
        [
          goal.archived && goal.minute == null ? null : minute(goal),
          goal.penalty &&
            td(goal.archived ? "chart.sit.penalty" : "match.penAbbr"),
          goal.ownGoal && td("match.wcm.ownGoal"),
          goal.extra && td("match.extraTimeShort"),
        ]
          .filter(Boolean)
          .join(" "),
      );
  }
  return Array.from(groups, ([id, group]) => (
    <span key={id}>
      {group.name}{" "}
      {group.minutes.length > 1 && group.minutes.every((value) => !value)
        ? `×${group.minutes.length}`
        : group.minutes.join(", ")}
    </span>
  ));
}

export function SummaryBanner({ review, afterNote, phoneTitle, href, picker }) {
  const { t, td, locale } = useI18n();
  const timeZone = useVisitorTimeZone();
  const { match, halfTime } = review;
  const notice =
    match.archive?.partialGoals && review.archived?.length
      ? "partialGoals"
      : match.archive || reviewedInterval(match)
        ? "partial"
        : match.coverage?.notice;
  const goals = review.archived?.length ? review.archived : review.goals;
  const stadium =
    typeof match.stadium === "string" ? match.stadium : match.stadium?.name;
  const date = match.timeUtc || match.date;
  const reds = sentOff(review);
  const byClub = Object.fromEntries(
    sides.map((side) => [
      side,
      [
        ...scorers(goals, side, td),
        ...reds
          .filter((row) => row.side === side)
          .map((row) => (
            <span key={row.id} className="ms-red">
              <i role="img" aria-label={td("match.redCard")} />
              {row.player.split(" ").at(-1)} {minute(row)}
            </span>
          )),
      ],
    ]),
  );
  return (
    <section
      className="ms-banner scoreboard-main"
      aria-label={td("match.scoreboardAria")}
    >
      <style href="vega-match-summary" precedence="match-summary">
        {summaryStyles}
      </style>
      <h1
        className="sr-only"
        data-phone-title={phoneTitle}
        data-phone-anchor=".scoreboard-main"
      >
        {match.home.name} — {match.away.name}
      </h1>
      <div className="ms-round">{picker}</div>
      {sides.map((side) => {
        const team = match[side],
          name = team.name || td("match.teamUnknown");
        return (
          <Link
            key={side}
            className={`ms-team ms-${side}`}
            prefetch={false}
            href={href(team)}
          >
            <Media
              url={team.imageUrl}
              name={name}
              kind="club"
              className="ms-ghost"
              initials={false}
            />
            <Media
              url={team.imageUrl}
              name={name}
              kind="club"
              className="ms-badge"
              priority
            />
            <span className="ms-team-name">
              <strong title={name}>{clubLabel(name)}</strong>
              {byClub[side].length > 0 && <small>{byClub[side]}</small>}
            </span>
          </Link>
        );
      })}
      <div className="ms-score">
        <b>
          {show(match.home.score)}–{show(match.away.score)}
        </b>
        <span>
          {afterNote || t("home.fullTime")}
          {halfTime && (
            <span className="ms-ht">
              {t("common.halfTime")} {halfTime}
            </span>
          )}
        </span>
      </div>
      {goals.length + reds.length > 0 && (
        <div className="ms-mobile-scorers">
          {sides.map((side) => (
            <small key={side}>{byClub[side]}</small>
          ))}
        </div>
      )}
      <div className="ms-venue">
        {[
          stadium,
          date &&
            formatShortDate(date, locale, match.timeUtc ? timeZone : "UTC"),
        ]
          .filter(Boolean)
          .join(" · ")}
      </div>
      {match.status === "finished" && notice && (
        <p className="ms-coverage" role="status">
          {td(`match.coverage.${notice}`)}
        </p>
      )}
    </section>
  );
}

/** What the curve says, in one or two sentences: the lead lost, the players sent off, the goal that decided. */
function Tale({ match, story }) {
  const { td } = useI18n();
  const team = (side) => clubLabel(match[side].name);
  const { led, start, reds, goal, kind, side, from, to } = story;
  const told = [
    led &&
      td("match.story.led", {
        ...led,
        team: team(led.side),
        minute: `${led.minute}′`,
      }),
    start && td("match.story.start", { ...start, team: team(start.side) }),
    reds.length > 0 &&
      td("match.story.reds", {
        names: reds.map((row) => `${row.player} (${minute(row)})`).join(", "),
      }),
    kind &&
      goal.player &&
      td(`match.story.${kind}`, {
        goal: `${goal.player} (${[minute(goal), goal.ownGoal && td("match.wcm.ownGoal")].filter(Boolean).join(", ")})`,
        team: side && team(side),
        from,
        to,
      }),
  ].filter(Boolean);
  return told.length > 0 && <p className="ms-tale">{told.join(" ")}</p>;
}

export default function MatchSummary({
  review,
  extra,
  probabilities,
  grades,
  leading,
  onNetwork,
  onStats,
}) {
  const f = useFootballData();
  const { match, goals } = review;
  const [requested, change] = useState("all");
  const period = review.periods.some(([id]) => id === requested)
    ? requested
    : "all";
  const [picked, setPicked] = useState(null);
  const [choice, setMode] = useState(null);
  const chart = useMemo(
    () => reviewedGoalClocks(probabilityLines(probabilities, extra), review),
    [probabilities, extra, review],
  );
  const changes = useMemo(() => goalChanges(goals, chart), [goals, chart]);
  const story = useMemo(
    () => matchStory(review, chart, changes),
    [review, chart, changes],
  );
  const players = useMatchPlayerStats(match);
  const windowed = useMemo(
    () => shotWindow(review, period, review.xgModel, extra),
    [review, period, extra],
  );
  const { rows } = windowed;
  const active =
    rows.find((row) => row.id === picked) ||
    // The goal that the sentence names, before the best chance scored.
    rows.find((row) => row.id === story?.goal?.id && row.point) ||
    rows
      .filter((row) => row.goal && row.point)
      .sort((a, b) => (windowed.vega ? b.shotXg - a.shotXg : b.xg - a.xg))[0] ||
    rows.find((row) => row.point) ||
    rows[0];
  const pick = (row) => setPicked(row.id);
  const onPlayer = (id) => {
    if (id) f.setPlayer(`${match.id}:${id}`);
  };
  const shooter = active?.playerId;
  const imageUrl = shooter
    ? (Array.isArray(players.data) &&
        players.data.find(({ player }) => player?.id === shooter)?.player
          ?.image_url) ||
      grades.get(shooter)?.imageUrl ||
      leading.find((row) => playerOf(row) === shooter)?.imageUrl
    : null;
  const hasShootout = match.shots?.some((s) => shotPeriod(s) === SHOOTOUT);
  return (
    <div className="ms-summary">
      {story && <Tale match={match} story={story} />}
      <div className="ms-stage">
        <MatchStory
          match={match}
          review={review}
          chart={chart}
          windowed={windowed}
          active={active}
          pick={pick}
          goalChanges={changes}
          periods={review.periods}
          period={period}
          change={change}
          mode={choice}
          setMode={setMode}
          hasVega={review.xgModel === "vega"}
          hasRaw={review.xgModel === "xg"}
        />
        {active && (
          <Moment
            period={period}
            review={review}
            windowed={windowed}
            active={active}
            pick={pick}
            changes={changes}
            onPlayer={onPlayer}
            imageUrl={imageUrl}
          />
        )}
      </div>
      {(review.bare || review.timeline) && (
        <MatchSummaryTimeline
          match={match}
          timeline={review.timeline}
          archived={review.archived}
        />
      )}
      <MatchReading
        review={review}
        active={active}
        chart={chart}
        onNetwork={onNetwork}
        onStats={onStats}
      />
      {hasShootout && <MatchShotMap match={match} initialPeriod={SHOOTOUT} />}
    </div>
  );
}
