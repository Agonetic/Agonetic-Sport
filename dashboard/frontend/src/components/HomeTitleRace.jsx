"use client";
import React, { useEffect, useRef, useState } from "react";
import Link from "next/link";
import Icon from "./Icon.jsx";
import { Media } from "./UI.jsx";
import { useFootballData } from "../hooks/FootballContext.jsx";
import useBoxWidth from "../hooks/useBoxWidth.js";
import useCrestColours from "../hooks/useCrestColours.js";
import { seasonProjectionResource } from "../services/forecasts.js";
import { officialRace, seasonDays, seasonEnd } from "../services/home-race.js";
import { useResource } from "../services/resources.js";
import { usePointsTaken } from "../hooks/usePointsTaken.js";

import { useI18n } from "../i18n/I18nProvider.jsx";
import { pluralKey } from "../i18n/engine.js";
import {
  ChartGrid,
  ChartTip,
  clubLabel,
  FormDots,
  Kicker,
} from "./HomeCommon.jsx";
import { shortCompetition } from "../services/home-insights.js";
const RACE_SIZE = 6;
const P = { l: 26, r: 30, t: 12, b: 22 };
/** The crests at the lines' ends, moved apart so that two clubs on the same points are both read. */
function crestHeights(ends, room, low) {
  const order = ends.map((y, i) => ({ y, i })).sort((a, b) => a.y - b.y);
  order.forEach((end, k) => {
    if (k) end.y = Math.max(end.y, order[k - 1].y + room);
  });
  for (let k = order.length - 1, most = low; k >= 0; k--, most -= room)
    order[k].y = Math.min(order[k].y, most);
  const out = [];
  for (const { y, i } of order) out[i] = y;
  return out;
}
const playedOf = (team) =>
  Number.isFinite(team?.played) ? team.played : (team?.cumulative?.length ?? 0);

/**
 * Points after every matchday; hovering shows the table at that matchday. With `days`, the axis is the whole season's,
 * and `end` (seasonEnd) draws each club's way to its projected points: dotted, since it has not happened.
 */
function RaceChart({ teams, played, focus, onFocus, days, end }) {
  const { t } = useI18n();
  const [day, setDay] = useState(null);
  const [container, width] = useBoxWidth(520);
  // The club being read has its colour, the one seen first at the end before the leader of the day; the others are the
  // crowd behind it.
  const lit =
    focus ||
    teams.find((team) => team.id === end?.first.id)?.id ||
    teams[0]?.id;
  const colour = useCrestColours(teams.find((team) => team.id === lit));
  const inkOf = (team) =>
    team.id === lit ? "var(--club)" : "var(--chart-rest)";
  const W = Math.max(280, width),
    H = Math.round(Math.max(198, Math.min(254, W * 0.56)));
  if (!teams.length)
    return (
      <div className="home-viz" ref={container}>
        <svg
          className="home-race-chart"
          viewBox={`0 0 ${W} ${H}`}
          aria-hidden="true"
        />
      </div>
    );
  const counts = teams.map((team) => team.cumulative.length);
  const now = Math.max(1, ...counts),
    n = Math.max(now, days || 0),
    minPlayed = Math.min(...counts),
    uneven = minPlayed < now,
    last = (team) => end?.points.get(team.id) ?? team.points,
    // A docked club may have had more before its last match than any has now.
    values = teams.flatMap((t) => [t.points, last(t), ...t.cumulative]),
    top = Math.max(3, ...values) + 2,
    low = Math.min(0, ...values);
  const X = (i) => P.l + (i / n) * (W - P.l - P.r),
    Y = (v) => H - P.b - ((v - low) / (top - low)) * (H - P.t - P.b);
  const step = top - low > 60 ? 20 : top - low > 30 ? 10 : 5;
  const first = Math.ceil(low / step);
  const grid = Array.from(
    { length: Math.floor(top / step) - first + 1 },
    (_, i) => (first + i) * step,
  );
  const every = Math.max(
    n > 24 ? 4 : n > 12 ? 2 : 1,
    Math.ceil((n * 42) / (W - P.l - P.r)),
  );
  const points = (t, j) =>
    t.cumulative[Math.min(j, t.cumulative.length) - 1] ?? 0;
  const ends = crestHeights(
    teams.map((team) => Y(last(team))),
    17,
    H - P.b - 2,
  );
  function move(event) {
    const rect = event.currentTarget.getBoundingClientRect(),
      vx = ((event.clientX - rect.left) / rect.width) * W;
    const at = Math.max(
      1,
      Math.min(n, Math.round(((vx - P.l) / (W - P.l - P.r)) * n)),
    );
    // Nothing is known between today and the season's end but that end.
    setDay(at <= now ? at : end ? n : now);
  }
  const ahead = day > now;
  const standings =
    day &&
    teams
      .map((t) => ({
        t,
        played: t.cumulative.length,
        pending: !ahead && day > t.cumulative.length,
        points: ahead ? last(t) : points(t, day),
      }))
      .sort((a, b) => b.points - a.points || b.played - a.played);
  return (
    <div className="home-viz" ref={container} style={colour}>
      <svg
        className="home-race-chart"
        viewBox={`0 0 ${W} ${H}`}
        role="img"
        aria-label={t(pluralKey("home.titleRaceAria", played), {
          count: teams.length,
          played,
        })}
        onPointerMove={move}
        onPointerLeave={() => setDay(null)}
      >
        <rect x="0" y="0" width={W} height={H} fill="transparent" />
        <ChartGrid ticks={grid} width={W} padding={P} y={Y} inset={7} />
        {Array.from({ length: n }, (_, i) => i + 1)
          .filter((i) => (n - i) % every === 0)
          .map((i) => (
            <text
              key={i}
              x={X(i)}
              y={H - 6}
              textAnchor="middle"
              className="home-axis"
            >
              {t("common.matchdayShort", { day: i })}
            </text>
          ))}
        {day && (
          <line
            x1={X(day)}
            x2={X(day)}
            y1={P.t}
            y2={H - P.b}
            className="home-guide"
          />
        )}
        {end && (
          <g className="home-race-now">
            <line x1={X(now)} x2={X(now)} y1={P.t} y2={H - P.b} />
            <text x={X(now) + 6} y={P.t + 8} className="home-axis">
              {t("common.today")}
            </text>
          </g>
        )}
        {[...teams]
          .sort((a, b) => (a.id === lit) - (b.id === lit))
          .map((t) => (
            <g key={t.id}>
              <path
                d={[0, ...t.cumulative]
                  .map(
                    (v, j) =>
                      `${j ? "L" : "M"}${X(j).toFixed(1)},${Y(v).toFixed(1)}`,
                  )
                  .join("")}
                fill="none"
                stroke={inkOf(t)}
                strokeWidth="2"
                strokeLinejoin="round"
                onPointerEnter={() => onFocus(t.id)}
                onPointerLeave={() => onFocus(null)}
              />
              {end && (
                <path
                  className="home-race-ahead"
                  d={`M${X(t.cumulative.length).toFixed(1)},${Y(t.cumulative.at(-1) ?? 0).toFixed(1)}L${X(n).toFixed(1)},${Y(last(t)).toFixed(1)}`}
                  stroke={inkOf(t)}
                  onPointerEnter={() => onFocus(t.id)}
                  onPointerLeave={() => onFocus(null)}
                />
              )}
              {day && day <= t.cumulative.length && (
                <circle
                  cx={X(day)}
                  cy={Y(points(t, day))}
                  r="3"
                  fill={inkOf(t)}
                />
              )}
            </g>
          ))}
      </svg>
      {teams.map((team, i) => (
        <span
          key={team.id}
          className="home-race-end"
          style={{ top: `${(ends[i] / H) * 100}%` }}
          aria-hidden="true"
        >
          <Media defer name={team.name} url={team.imageUrl} className="crest" />
        </span>
      ))}
      {standings && (
        <ChartTip x={(X(day) / W) * 100} y={(Y(standings[0].points) / H) * 100}>
          <b>
            {ahead ? t("home.raceEndTitle") : t("common.matchday", { day })}
          </b>
          {standings.map(({ t: team, played, pending, points: pts }) => (
            <span
              className={`home-tip-row${pending ? " is-pending" : ""}`}
              key={team.id}
            >
              <i style={{ background: inkOf(team) }} />
              {clubLabel(team.name)}
              <b>
                {Math.round(pts)} {t("common.pts")}
                {pending && (
                  <small> ({t("home.titleRacePlayedShort", { played })})</small>
                )}
              </b>
            </span>
          ))}
        </ChartTip>
      )}
      {uneven && (
        <p className="home-race-note">
          {t("home.titleRaceUneven", { min: minPlayed, max: now })}
        </p>
      )}
    </div>
  );
}

/** Points after every game for the top six of each followed league. */
export default function TitleRace({ tables, competitions, initial }) {
  const f = useFootballData(),
    { t } = useI18n(),
    [league, setLeague] = useState(initial),
    [focus, setFocus] = useState(null);
  const tabsScroll = useRef(null);
  useEffect(() => {
    const scroller = tabsScroll.current;
    if (!scroller) return;
    const updateEdges = () => {
      const { scrollLeft, scrollWidth, clientWidth } = scroller;
      scroller.toggleAttribute("data-overflow-left", scrollLeft > 1);
      scroller.toggleAttribute(
        "data-overflow-right",
        scrollWidth - clientWidth - scrollLeft > 1,
      );
    };
    // Its first call comes with the next layout, before the paint.
    const observer = new ResizeObserver(updateEdges);
    observer.observe(scroller);
    for (const button of scroller.children) observer.observe(button);
    scroller.addEventListener("scroll", updateEdges, { passive: true });
    return () => {
      observer.disconnect();
      scroller.removeEventListener("scroll", updateEdges);
    };
  }, [tables]);
  const table = tables.find((tbl) => tbl.leagueId === league) || tables[0];
  const taken = usePointsTaken(table.leagueId, f.season);
  const topTeams = (taken ? officialRace(table, taken) : table.rows).slice(
      0,
      RACE_SIZE,
    ),
    leader = topTeams[0],
    second = topTeams[1],
    playedCounts = topTeams.map(playedOf),
    maxPlayed = playedCounts.length ? Math.max(...playedCounts) : 0,
    minPlayed = playedCounts.length ? Math.min(...playedCounts) : 0,
    uneven = minPlayed < maxPlayed;
  const length = seasonDays(table.leagueId, table.teamCount);
  const projection = useResource(
    ...seasonProjectionResource(table.leagueId, f.season),
    Boolean(length),
  );
  const end =
    taken &&
    seasonEnd(
      topTeams.map((team) => ({ ...team, played: playedOf(team) })),
      projection.value?.teams,
      length,
    );
  // The season's whole length is drawn from the first instant, and given up only once there is no end to show on it.
  const waits = Boolean(length && (projection.loading || !taken));
  const days = end || waits ? length : null;
  const finish = (team) => Math.round(end.points.get(team.id));
  const rival = end && (end.first.id === leader.id ? end.other : end.first);
  return (
    <>
      <style href="vega-overview-title-race" precedence="overview">
        {styles}
      </style>

      <article className="card home-race">
        <div className="home-card-head">
          <Kicker>{t("home.titleRaceKicker")}</Kicker>
          <Link
            prefetch={false}
            className="inline-link"
            href={f.href("/competitions/", { id: table.leagueId })}
          >
            {t("home.fullStandings")} <Icon name="arrow" />
          </Link>
        </div>
        {tables.length > 1 && (
          <div
            className="home-tabs"
            role="group"
            aria-label={t("home.leagueLabel")}
          >
            <div className="home-tabs-scroll" ref={tabsScroll}>
              {tables.map((tbl) => {
                const c = competitions.get(tbl.leagueId);
                const name = c?.name || tbl.leagueId;
                const short = shortCompetition(tbl.leagueId, name);
                return (
                  <button
                    key={tbl.leagueId}
                    type="button"
                    data-league={shortCompetition(tbl.leagueId)}
                    aria-pressed={tbl.leagueId === table.leagueId}
                    aria-label={
                      short && short !== name ? `${name} ${short}` : name
                    }
                    title={c?.name || tbl.leagueId}
                    onClick={() => {
                      setLeague(tbl.leagueId);
                      setFocus(null);
                    }}
                  >
                    <Media
                      defer
                      name={c?.name || ""}
                      url={c?.imageUrl}
                      className="crest home-crest-xs"
                    />
                    {(tbl.leagueId === table.leagueId || tables.length < 4) && (
                      <span>{c?.name || tbl.leagueId}</span>
                    )}
                    <small>{short}</small>
                  </button>
                );
              })}
            </div>
          </div>
        )}
        {days && (
          <p className="home-race-say">
            {end
              ? t(`home.race.${end.kind}`, {
                  leader: clubLabel(leader.name),
                  club: clubLabel(rival.name),
                  leaderPoints: finish(leader),
                  clubPoints: finish(rival),
                })
              : "\u00a0"}
          </p>
        )}
        <div className="home-race-body" data-end={days ? "" : undefined}>
          <div className="home-race-plot">
            <div className="home-plot-head">
              <b>{t("home.perDay")}</b>
              <span>
                {t("common.matchdayShort", { day: maxPlayed })}
                {days && ` / ${days}`}
              </span>
            </div>
            <RaceChart
              key={table.leagueId}
              teams={taken ? topTeams : []}
              played={table.played}
              focus={focus}
              onFocus={setFocus}
              days={days}
              end={end}
            />
          </div>
          <div className="home-race-legend">
            <div className="home-race-table-head home-columns">
              <span>{t("home.club")}</span>
              <span>{t("common.form")}</span>
              <span>{t("home.points")}</span>
              {days && (
                <span title={t("home.raceEndTitle")}>{t("home.raceEnd")}</span>
              )}
            </div>
            {topTeams.map((team, i) => {
              const teamPlayed = playedOf(team);
              return (
                <Link
                  key={team.id}
                  className="home-race-row"
                  href={f.href("/clubs/", { id: team.id })}
                  prefetch={false}
                  onPointerEnter={() => setFocus(team.id)}
                  onPointerLeave={() => setFocus(null)}
                  onFocus={() => setFocus(team.id)}
                  onBlur={() => setFocus(null)}
                >
                  <Media
                    defer
                    name={team.name}
                    url={team.imageUrl}
                    className="crest"
                  />
                  <span className="home-table-club" title={team.name}>
                    {clubLabel(team.name)}
                    {taken && second && (
                      <span className="sr-only">
                        {i
                          ? leader.points > team.points
                            ? t("home.pointsBehind", {
                                diff: leader.points - team.points,
                              })
                            : t("home.levelOnPoints")
                          : leader.points > second.points
                            ? t("home.pointsAhead", {
                                diff: leader.points - second.points,
                              })
                            : t("home.levelOnPoints")}
                      </span>
                    )}
                  </span>
                  <FormDots letters form={team.form} />
                  <span className="home-race-pts">
                    <b>{taken ? team.points : "—"}</b>
                    {uneven && (
                      <small
                        className={
                          teamPlayed < maxPlayed ? "is-behind" : undefined
                        }
                        title={t("home.titleRacePlayedTitle", {
                          played: teamPlayed,
                        })}
                      >
                        {t("home.titleRacePlayedShort", { played: teamPlayed })}
                      </small>
                    )}
                  </span>
                  {days && (
                    <span
                      className="home-race-finish"
                      data-first={team.id === end?.first.id ? "" : undefined}
                    >
                      {end ? finish(team) : "—"}
                    </span>
                  )}
                </Link>
              );
            })}
          </div>
        </div>
      </article>
    </>
  );
}

// Keep the league chart and its responsive table together when the season has standings.
// --points-width: « 17 m. » under the points, and the column's title, are longer in some languages.
const styles = /* CSS */ `
.home-tabs {
  overflow: hidden;
}
.home-tabs-scroll {
  overflow-x: auto;
  scrollbar-width: none;
}
.home-tabs button {
  display: inline-flex;
  align-items: center;
  background: none;
  font: inherit;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
}
.home-race {
  container-type: inline-size;
  display: flex;
  flex-direction: column;
}
.home-race-body {
  display: grid;
  flex: 1;
}
.home-race-legend {
  display: flex;
  flex-direction: column;
  align-self: stretch;
  justify-content: space-between;
}
.home-race-row {
  display: grid;
  align-items: center;
  color: inherit;
}
.home-race-row b {
  color: var(--ink-strong);
}
.home-race-pts {
  align-items: flex-end;
  line-height: 1;
}
.home-race-pts small {
  margin-top: 3px;
  color: var(--muted);
}
.home-race-pts small.is-behind {
  color: var(--ink);
}
.home-race-say {
  margin: 12px 0 0;
  color: var(--ink-strong);
  font-size: var(--text-lg);
  font-weight: 560;
  line-height: 1.35;
  text-wrap: balance;
}
.home-race-now line {
  stroke: var(--muted);
  stroke-dasharray: 3 3;
}
.home-race-ahead {
  fill: none;
  stroke-width: 2;
  stroke-dasharray: 2 5;
  stroke-linecap: round;
}
.home-race-note {
  margin: 6px 0 0;
  color: var(--muted);
  font-size: var(--text-xs);
}
.home-race-end {
  position: absolute;
  right: 4px;
  transform: translateY(-50%);
  pointer-events: none;
}
.home-race-end .crest {
  display: block;
  width: 16px;
  height: 16px;
}

:root .home-page .home-tabs {
  max-width: 100%;
  border: 0;
  border-radius: 999px;
  background: var(--pill-track);
  box-shadow: inset 0 0 0 1px var(--pill-quiet);
}
.home-tabs-scroll[data-overflow-left] {
  --fade-left: 14px;
}
.home-tabs-scroll[data-overflow-right] {
  --fade-right: 14px;
}
.home-tabs-scroll:is([data-overflow-left], [data-overflow-right]) {
  mask-image: linear-gradient(
    to right,
    transparent,
    black var(--fade-left, 0px),
    black calc(100% - var(--fade-right, 0px)),
    transparent
  );
  scroll-padding-inline: var(--fade-left, 0px) var(--fade-right, 0px);
}
:root .home-page .home-tabs button {
  height: 30px;
  border: 0;
  border-radius: 999px;
  color: var(--muted);
}
:root .home-page .home-tabs button:hover {
  background: var(--pill-quiet);
  color: var(--ink-strong);
}
:root .home-page .home-tabs button[aria-pressed="true"] {
  background: var(--pill-fill);
  color: var(--pill-ink);
}

:root main.workspace.home-page {
  .home-tabs {
    margin: 0;
    padding: 0;
    width: 100%;
  }
  .home-tabs-scroll {
    width: 100%;
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin: 0;
    padding: 4px 5px;
    background: var(--overview-panel);
    border: 1px solid var(--border);
    gap: 2px;
  }
  .home-tabs-scroll button {
    min-width: 32px;
    min-height: 30px;
    justify-content: center;
    flex: 1;
    font-size: 12px;
    padding: 3px 8px;
    gap: 7px;
  }
  .home-tabs-scroll button[aria-pressed="true"] {
    flex: 1.4 0 auto;
    padding-inline: 16px;
  }
  .home-tabs-scroll small {
    display: none;
  }
  .home-tabs-scroll .crest {
    width: 18px;
    height: 18px;
  }
  .home-race-body {
    grid-template-columns: minmax(0, 1.38fr) minmax(288px, 1fr);
    align-items: start;
    gap: 19px;
    padding: 11px 0 0;
  }
  .home-race-plot,
  .home-race-legend {
    min-width: 0;
  }
  .home-race-plot .home-viz {
    margin-top: 5px;
  }
  .home-race-legend {
    gap: 0;
    --form-width: 84px;
    --points-width: minmax(30px, auto);
    --table-gap: 8px;
  }
  .home-race-table-head {
    grid-template-columns: 1fr var(--form-width) var(--points-width);
    gap: var(--table-gap);
  }
  .home-race-table-head span:nth-child(2) {
    text-align: center;
  }
  [data-end] .home-race-table-head {
    grid-template-columns: 1fr var(--form-width) var(--points-width) 32px;
  }
  .home-race-table-head span:nth-child(4),
  .home-race-finish {
    text-align: right;
  }
  .home-race-row {
    grid-template-columns: 24px minmax(0, 1fr) var(--form-width) var(
        --points-width
      );
    min-height: 43px;
    gap: var(--table-gap);
    padding: 4px 0;
    border-top: 1px solid var(--border);
    border-bottom: 0;
  }
  [data-end] .home-race-row {
    grid-template-columns: 24px minmax(0, 1fr) var(--form-width) var(
        --points-width
      ) 32px;
  }
  .home-race-finish {
    color: var(--muted);
    font-size: 15px;
  }
  .home-race-finish[data-first] {
    color: var(--ink-strong);
    font-weight: 620;
  }
  .home-race-row .crest {
    width: 24px;
    height: 24px;
  }
  .home-race-pts {
    grid-column: 4;
    display: grid;
    text-align: right;
  }
  .home-race-pts b {
    font-size: 15px;
    line-height: 1.25;
    font-weight: 620;
  }
  .home-race-pts small {
    font-size: 10px;
    white-space: nowrap;
    line-height: 1.15;
  }
  .home-race-row .home-form {
    display: flex;
    justify-content: flex-end;
    gap: 3px;
  }
  .home-race-row .home-form i {
    display: grid;
    place-items: center;
    flex: 1;
    max-width: 15px;
    height: 20px;
    border-radius: 3px;
    background: color-mix(in srgb, currentColor 18%, transparent);
    color: var(--overview-secondary);
    font-size: 9px;
    font-weight: 630;
    font-style: normal;
  }
  .home-race-row .home-form i.home-form-W {
    color: light-dark(#105c3c, #58d4a0);
  }
  .home-race-row .home-form i.home-form-L {
    color: light-dark(
      color-mix(in srgb, var(--danger) 74%, var(--ink-strong)),
      #ef9292
    );
  }
}
@container (max-width:740px) {
  :root main.workspace.home-page {
    .home-race-body {
      gap: 12px;
      grid-template-columns: minmax(0, 1.25fr) minmax(241px, 1fr);
    }
    .home-race-legend {
      --table-gap: 5px;
      --form-width: 68px;
    }
    .home-race-row .home-form {
      gap: 2px;
    }
    .home-tabs-scroll button,
    .home-tabs-scroll button[aria-pressed="true"] {
      padding-inline: 7px;
    }
  }
}
@container (max-width:520px) {
  :root main.workspace.home-page {
    .home-race-body {
      grid-template-columns: minmax(0, 1fr);
      gap: 8px;
    }
    .home-race-legend {
      --table-gap: 8px;
      --form-width: 84px;
    }
    .home-race-row {
      min-height: 42px;
    }
    .home-race-row .home-form {
      gap: 3px;
    }
    .home-tabs {
      border-radius: 11px;
    }
    .home-tabs-scroll {
      display: grid;
      grid-template-columns: repeat(5, minmax(0, 1fr));
      border-radius: 11px;
      padding: 4px;
    }
    .home-tabs-scroll button,
    .home-tabs-scroll button[aria-pressed="true"] {
      padding: 0;
      gap: 4px;
      border-radius: 8px;
      min-height: 31px;
    }
    .home-tabs-scroll button > span:not(.crest) {
      display: none;
    }
    .home-tabs-scroll small {
      display: inline;
      font-size: 10px;
    }
    .home-tabs-scroll .crest {
      width: 15px;
      height: 15px;
    }
  }
}
@media (min-width: 980px) and (max-width: 1129px) {
  :root main.workspace.home-page {
    .home-race-plot .home-viz {
      margin-top: 24px;
    }
    .home-race-body {
      grid-template-columns: minmax(0, 1fr) minmax(240px, 0.95fr);
    }
    .home-race-legend {
      --table-gap: 4px;
    }
    .home-tabs-scroll button[aria-pressed="true"] {
      flex: 1 0 auto;
    }
    .home-tabs-scroll button {
      min-width: 26px;
      padding-inline: 5px;
    }
  }
}
@media (max-width: 359px) {
  :root main.workspace.home-page {
    .home-tabs-scroll .crest {
      width: 13px;
      height: 13px;
    }
    .home-tabs-scroll small {
      font-size: 9px;
    }
    .home-race-legend {
      --table-gap: 5px;
      --form-width: 72px;
      --points-width: minmax(26px, auto);
    }
  }
}
`;
