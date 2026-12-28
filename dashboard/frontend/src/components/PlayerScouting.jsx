"use client";
import React, { useMemo, useState } from "react";
import { useFootballData } from "../hooks/FootballContext.jsx";
import useActorRead from "../hooks/useActorRead.js";
import useWidth from "../hooks/useWidth.js";
import { actorReadParams } from "../services/actor-reads.js";
import { clubLabel } from "../services/club-names.js";
import { advancedMetric } from "../services/scouting.js";
import {
  averageFinisher,
  finishingRun,
  passes,
  scoutingGames,
  sumOf,
  teamShooters,
  totalsOf,
} from "../services/player-scouting.js";
import { Media, Segments, Skeleton } from "./UI.jsx";
import Icon from "./Icon.jsx";
import { DistributionStrip, chartTokens } from "./PlayerScoutCharts.jsx";
import { useI18n } from "../i18n/I18nProvider.jsx";
import {
  formatLocalizedNumber,
  formatShortIsoDate,
  localizePlayerMetricShort,
} from "../i18n/details-client.js";
import { FILTER_GROUPS, WORDS } from "./player-scouting-words.js";
import s from "./PlayerScouting.module.css";

const SEASONS_BACK = 3;
const QUALITY = [0.1, 0.2, 0.3, 0.4, 0.5];
const METRICS = {
  finishing: ["goals", "npxg", "xgot", "shots", "shotsOnTarget", "touchesBox"],
  supply: ["npxg", "shots", "touchesBox", "touches"],
  creating: [
    "xa",
    "assists",
    "chancesCreated",
    "bigChancesCreated",
    "passesFinalThird",
    "passAccuracy",
    "dribbles",
    "wasFouled",
  ],
  ball: [
    "recoveries",
    "tackles",
    "interceptions",
    "duelsWon",
    "duelRate",
    "defensiveActions",
    "clearances",
    "blocks",
  ],
};
const RATIOS = {
  passAccuracy: (row) => [row.passesAccurate, row.passesAttempted],
  duelRate: (row) => [
    row.duelsWon,
    Number.isFinite(row.duelsWon) && Number.isFinite(row.duelsLost)
      ? row.duelsWon + row.duelsLost
      : null,
  ],
};
const perMatch = (row, key) => {
  if (!RATIOS[key]) return Number.isFinite(row[key]) ? row[key] : null;
  const [part, whole] = RATIOS[key](row);
  return whole > 0 && Number.isFinite(part) ? (100 * part) / whole : null;
};

function useWords() {
  const { lang, locale, t, td } = useI18n();
  const words = WORDS[lang] || WORDS.en;
  const number = (value, digits = 0) =>
    value == null ? "–" : formatLocalizedNumber(value, digits, locale);
  const signed = (value, digits = 1) =>
    `${value > 0 ? "+" : value < 0 ? "−" : ""}${number(Math.abs(value), digits)}`;
  const share = (value) =>
    value < 0.01 ? "< 1 %" : `${number(100 * value)} %`;
  return { words, number, signed, share, locale, t, td };
}

function Tile({ title, aside, className = "", children }) {
  return (
    <section className={`${s.tile} ${className}`}>
      {(title || aside) && (
        <header>
          <h3>{title}</h3>
          {aside && <span>{aside}</span>}
        </header>
      )}
      {children}
    </section>
  );
}

/** One column per match: `whole` behind, `part` in front, a dot per goal. A click keeps the page on that match. */
function MatchStrip({ games, value, chosen, onChoose, onRead }) {
  const { words, number } = useWords();
  const bars = games.map((game) => ({ game, ...value(game) }));
  const top = Math.max(...bars.map((b) => b.whole ?? b.part ?? 0), 0.01);
  return (
    <div className={s.strip} style={{ "--games": games.length }}>
      {bars.map(({ game, part, whole, goals = 0, digits = 1 }) => (
        <button
          type="button"
          key={game.id}
          aria-pressed={chosen === game.id}
          aria-label={`${clubLabel(game.opponent.name)} ${game.own.score}–${game.opponent.score}, ${number(part, digits)}`}
          title={words.keepMatch}
          onClick={() => onChoose(chosen === game.id ? null : game.id)}
          onPointerEnter={() => onRead(game.id)}
          onPointerLeave={() => onRead(null)}
          onFocus={() => onRead(game.id)}
          onBlur={() => onRead(null)}
        >
          <span className={s.column}>
            <span className={s.goals}>
              {Array.from({ length: goals }, (_, i) => (
                <i key={i} />
              ))}
            </span>
            <span
              className={s.bar}
              data-whole={whole != null ? "" : undefined}
              style={{ height: `${(74 * (whole ?? part ?? 0)) / top}%` }}
            >
              {whole != null && (
                <span
                  style={{ height: `${whole ? (100 * part) / whole : 0}%` }}
                />
              )}
            </span>
          </span>
          <Media
            url={game.opponent.imageUrl}
            name={game.opponent.name}
            size={20}
            className={`crest ${s.crest}`}
          />
        </button>
      ))}
    </div>
  );
}

const across = (y) => 68 - y;

function ShotMap({ shots, read, onRead }) {
  const { words } = useWords();
  const drawn = shots
    .filter((shot) => shot.spot)
    .sort((a, b) => a.goal - b.goal || b.xg - a.xg);
  const lit = drawn.find((shot) => shot.id === read);
  const path = (shot) =>
    shot.mouth && (
      <line
        key={shot.id}
        x1={across(shot.spot.y)}
        y1={105 - shot.spot.x}
        x2={across(shot.mouth.y)}
        y2="0"
      />
    );
  return (
    <svg
      className={s.map}
      viewBox="0 -2.6 68 51"
      role="group"
      aria-label={words.shotMap}
      onPointerLeave={() => onRead(null)}
    >
      <rect className={s.grass} x="0" y="-2.6" width="68" height="51" />
      <path
        className={s.mown}
        d="M0 5.5H68M0 16.5H68M0 27.5H68M0 38.5H68"
        strokeWidth="5.5"
      />
      <g className={s.lines}>
        <path d="M0 48.4V0H68V48.4M13.84 0V16.5H54.16V0M24.84 0V5.5H43.16V0M26.69 16.5A9.15 9.15 0 0 0 41.31 16.5M25.83 48.4A9.15 9.15 0 0 1 42.17 48.4" />
        <path className={s.frame} d="M30.34 0V-1.7H37.66V0" />
      </g>
      <g className={s.flights}>{drawn.filter((shot) => shot.goal).map(path)}</g>
      {lit && <g className={s.flight}>{path(lit)}</g>}
      {drawn.map((shot) => (
        <circle
          key={shot.id}
          className={s.shot}
          data-goal={shot.goal || undefined}
          data-framed={shot.framed || undefined}
          data-lit={shot.id === read || undefined}
          cx={across(shot.spot.y)}
          cy={105 - shot.spot.x}
          r={0.55 + 1.45 * Math.sqrt(shot.xg)}
          tabIndex={0}
          role="img"
          aria-label={`${shot.minute}′ ${shot.goal ? words.goal : words.noGoal}`}
          onPointerEnter={() => onRead(shot.id)}
          onFocus={() => onRead(shot.id)}
          onClick={() => onRead(shot.id)}
        />
      ))}
    </svg>
  );
}

const POST = 30.34;
const WIDE = 7.32 / 3;
const TALL = 2.44 / 3;

/** The goal as the shooter sees it: where each shot on target crossed the line. */
function GoalMouth({ shots, read, onRead }) {
  const { words } = useWords();
  const framed = shots.filter((shot) => shot.framed && shot.mouth);
  const cells = Array.from({ length: 9 }, () => ({ shots: 0, goals: 0 }));
  const place = (shot) => ({
    x: 7.32 - (shot.mouth.y - POST),
    y: 2.44 - shot.mouth.z,
  });
  for (const shot of framed) {
    const at = place(shot);
    const column = Math.max(0, Math.min(2, Math.floor(at.x / WIDE)));
    const row = Math.max(0, Math.min(2, Math.floor(at.y / TALL)));
    const cell = cells[row * 3 + column];
    cell.shots++;
    if (shot.goal) cell.goals++;
  }
  const most = Math.max(1, ...cells.map((cell) => cell.shots));
  return (
    <svg
      className={s.mouth}
      viewBox="-0.35 -0.32 8.02 3.02"
      role="group"
      aria-label={words.goalMouth}
      onPointerLeave={() => onRead(null)}
    >
      {cells.map((cell, i) => (
        <rect
          key={i}
          className={s.cell}
          x={(i % 3) * WIDE}
          y={Math.floor(i / 3) * TALL}
          width={WIDE}
          height={TALL}
          style={{
            opacity: cell.shots ? 0.08 + (0.34 * cell.shots) / most : 0,
          }}
        />
      ))}
      <path
        className={s.net}
        d={[
          ...Array.from({ length: 23 }, (_, i) => `M${(i + 1) * 0.305} 0V2.44`),
          ...Array.from({ length: 7 }, (_, i) => `M0 ${(i + 1) * 0.305}H7.32`),
        ].join("")}
      />
      <path className={s.ground} d="M-0.35 2.44H7.67" />
      <path className={s.posts} d="M0 2.44V0H7.32V2.44" />
      {framed.map((shot) => {
        const at = place(shot);
        return (
          <circle
            key={shot.id}
            className={s.shot}
            data-goal={shot.goal || undefined}
            data-framed=""
            data-lit={shot.id === read || undefined}
            cx={at.x}
            cy={at.y}
            r="0.1"
            onPointerEnter={() => onRead(shot.id)}
            onClick={() => onRead(shot.id)}
          />
        );
      })}
      {cells.map(
        (cell, i) =>
          cell.shots > 0 && (
            <text
              key={i}
              x={(i % 3) * WIDE + 0.12}
              y={Math.floor(i / 3) * TALL + 0.28}
            >
              {cell.goals}/{cell.shots}
            </text>
          ),
      )}
    </svg>
  );
}

const ChancesKey = () => (
  <span className={s.key}>
    <i data-line="" /> xG
  </span>
);

/** Goals in each class against the goals its chances were worth (the line across). */
function Classes({ shots, classes, of }) {
  const { words, number } = useWords();
  const rows = classes.map((label) => ({ label, shots: 0, goals: 0, xg: 0 }));
  for (const shot of shots) {
    const row = rows[of(shot)];
    if (!row) continue;
    row.shots++;
    row.xg += shot.xg;
    if (shot.goal) row.goals++;
  }
  const top = Math.max(1, ...rows.map((r) => Math.max(r.goals, r.xg)));
  return (
    <ol className={s.classes}>
      {rows.map((row) => (
        <li
          key={row.label}
          title={`${row.goals} ${words.goals} · ${number(row.xg, 1)} xG · ${row.shots} ${words.shots}`}
        >
          <b>{row.shots ? row.goals : ""}</b>
          <span className={s.well}>
            <span style={{ height: `${(100 * row.goals) / top}%` }} />
            {row.shots > 0 && (
              <i style={{ bottom: `${(100 * row.xg) / top}%` }} />
            )}
          </span>
          <small>{row.label}</small>
        </li>
      ))}
    </ol>
  );
}

/** Goals minus xG over the seasons, shot after shot. */
function FinishingRun({ seasons, filter, current }) {
  const { words, signed } = useWords();
  const [box, width] = useWidth(560);
  const [at, setAt] = useState(null);
  const cuts = [];
  const shots = [];
  for (const { id, games } of seasons) {
    const from = shots.length;
    for (const game of games)
      for (const shot of game.shots)
        if (shot.mine && passes(filter)(shot)) shots.push({ ...shot, game });
    cuts.push({ id, from, to: shots.length });
  }
  const points = finishingRun(shots);
  const height = 216,
    left = 30,
    right = 46,
    head = 10,
    foot = 24;
  const top = Math.max(3, ...points.map((p) => Math.max(p.high, p.value))),
    low = Math.min(-3, ...points.map((p) => Math.min(p.low, p.value)));
  const x = (i) =>
    left + (i / Math.max(1, shots.length)) * (width - left - right);
  const y = (v) => head + ((top - v) / (top - low)) * (height - head - foot);
  const line = (list, value, first = 0) =>
    list
      .map((p, i) => `${x(i + first).toFixed(1)} ${y(value(p)).toFixed(1)}`)
      .join("L");
  const step = top - low > 24 ? 10 : top - low > 10 ? 5 : 2;
  const ticks = [];
  for (let v = Math.ceil(low / step) * step; v <= top; v += step) ticks.push(v);
  const now = cuts.find((cut) => cut.id === current);
  const last = points.at(-1);
  const seen = at != null ? points[at] : null;
  return (
    <div ref={box} className={s.run}>
      <svg
        width={width}
        height={height}
        role="img"
        aria-label={`${words.overSeasons} ${signed(last.value)}`}
        onPointerMove={(e) => {
          const { left: edge } = e.currentTarget.getBoundingClientRect();
          const i = Math.round(
            ((e.clientX - edge - left) / (width - left - right)) * shots.length,
          );
          setAt(i >= 1 && i <= shots.length ? i : null);
        }}
        onPointerLeave={() => setAt(null)}
      >
        {ticks.map((v) => (
          <g key={v}>
            <line
              className={v === 0 ? s.zero : s.grid}
              x1={left}
              x2={width - right}
              y1={y(v)}
              y2={y(v)}
            />
            <text x={left - 7} y={y(v) + 4} textAnchor="end">
              {signed(v, 0)}
            </text>
          </g>
        ))}
        <path
          className={s.band}
          d={`M${line(points, (p) => p.high)}L${points
            .map((p, i) => `${x(i).toFixed(1)} ${y(p.low).toFixed(1)}`)
            .reverse()
            .join("L")}Z`}
        />
        {cuts.map(({ id, from, to }) => (
          <g key={id}>
            {from > 0 && (
              <line
                className={s.cut}
                x1={x(from)}
                x2={x(from)}
                y1={head}
                y2={height - foot}
              />
            )}
            {x(to) - x(from) > 44 && (
              <text
                x={(x(from) + x(to)) / 2}
                y={height - 6}
                textAnchor="middle"
                data-now={id === current || undefined}
              >
                {id.replace(/20(\d\d)/g, "$1")}
              </text>
            )}
          </g>
        ))}
        <path className={s.past} d={`M${line(points, (p) => p.value)}`} />
        {now && now.to > now.from && (
          <path
            className={s.present}
            d={`M${line(points.slice(now.from, now.to + 1), (p) => p.value, now.from)}`}
          />
        )}
        <circle
          className={s.end}
          cx={x(shots.length)}
          cy={y(last.value)}
          r="4"
        />
        <text
          className={s.endText}
          x={x(shots.length) + 9}
          y={y(last.value) + 4}
        >
          {signed(last.value)}
        </text>
        {seen && (
          <circle className={s.seen} cx={x(at)} cy={y(seen.value)} r="4.5" />
        )}
      </svg>
      <p>
        {seen ? (
          <ShotLine shot={seen.shot} game={seen.shot.game} />
        ) : (
          <>
            <i className={s.bandKey} /> {words.bandKey}
          </>
        )}
      </p>
    </div>
  );
}

function ShotLine({ shot, game }) {
  const { words, number } = useWords();
  return (
    <>
      <b>{shot.minute}′</b> {clubLabel(game.opponent.name)} · {words[shot.body]}{" "}
      · {number(shot.xg, 2)} xG ·{" "}
      <b>{shot.goal ? words.goal : shot.framed ? words.saved : words.noGoal}</b>
    </>
  );
}

function Peers({ keys, profile, cohorts, ready, className }) {
  const { words, number, td, t } = useWords();
  const rows = ready
    ? keys.map((key) => advancedMetric(profile, key, cohorts)).filter(Boolean)
    : [];
  if (ready && !rows.length) return null;
  return (
    <Tile
      title={words.peers}
      aside={rows.length ? words.ofPeers(rows[0].peers) : null}
      className={className}
    >
      {!ready ? (
        <Skeleton label={words.peers} lines={5} />
      ) : (
        <ul className={`${s.peers} ${chartTokens}`}>
          {rows.map((metric) => (
            <li key={metric.key}>
              <span>
                {localizePlayerMetricShort(metric.key, t, td, metric.label)}
              </span>
              <b>
                {number(metric.value, metric.decimals)}
                {metric.unit && ` ${metric.unit}`}
              </b>
              <DistributionStrip metric={metric} showLabels={false} />
              <em>{words.rank(metric.rank)}</em>
            </li>
          ))}
        </ul>
      )}
    </Tile>
  );
}

function Filters({ shots, filter, onFilter }) {
  const { words, number } = useWords();
  const total = totalsOf(shots.filter(passes("all"))).xg || 1;
  const row = (key) => {
    const { shots: count, goals, xg } = totalsOf(shots.filter(passes(key)));
    if (!count && key !== filter && key !== "all") return null;
    return (
      <button
        type="button"
        key={key}
        aria-pressed={filter === key}
        onClick={() => onFilter(filter === key ? "all" : key)}
        style={{ "--share": Math.min(1, xg / total) }}
      >
        <span>{words.filters[key]}</span>
        <span>{count}</span>
        <b>{goals}</b>
        <span>{number(xg, 1)}</span>
      </button>
    );
  };
  return (
    <div className={s.filters}>
      <div className={s.filterHead} aria-hidden="true">
        <span />
        <span>{words.shotsHead}</span>
        <span>{words.goalsHead}</span>
        <span>xG</span>
      </div>
      {FILTER_GROUPS.map((group) => (
        <div key={group[0]}>{group.map(row)}</div>
      ))}
    </div>
  );
}

function Finishing({ games, scope, profile, cohorts, ready, id }) {
  const { words, number, signed, share } = useWords();
  const f = useFootballData();
  const [filter, setFilter] = useState("all");
  const [read, setRead] = useState(null);
  const earlier = useMemo(
    () =>
      (f.manifest?.seasons || [])
        .map((season) => season.id)
        .filter((season) => season < f.season)
        .sort()
        .reverse()
        .slice(0, SEASONS_BACK),
    [f.manifest, f.season],
  );
  const before = [
    usePastSeason(id, earlier[0]),
    usePastSeason(id, earlier[1]),
    usePastSeason(id, earlier[2]),
  ];
  const mine = useMemo(
    () => scope.flatMap((game) => game.shots.filter((shot) => shot.mine)),
    [scope],
  );
  const shots = mine.filter(passes(filter));
  const totals = totalsOf(shots);
  const gap = totals.goals - totals.xg;
  const average = averageFinisher(shots);
  const reading = shots.find((shot) => shot.id === read);
  const gameOf = (shot) => games.find((game) => game.id === shot.matchId);
  const seasons = [
    ...before.filter((season) => season?.games.length).reverse(),
    { id: f.season, games },
  ];
  return (
    <>
      <Tile className={s.verdict}>
        <div className={s.headline}>
          <strong data-down={gap < 0 || undefined}>{signed(gap)}</strong>
          <span>
            {gap < 0 ? words.gapUnder : words.gap}
            <small>
              {filter === "all" ? words.noPenalty : words.filters[filter]}
            </small>
          </span>
        </div>
        <dl>
          {[
            [words.goalsHead, totals.goals],
            ["xG", number(totals.xg, 1)],
            [words.shotsHead, totals.shots],
            [words.each, number(totals.each, 2)],
            [
              words.framed,
              totals.shots ? share(totals.framed / totals.shots) : "–",
            ],
          ].map(([label, value]) => (
            <div key={label}>
              <dt>{label}</dt>
              <dd>{value}</dd>
            </div>
          ))}
          {average && (
            <div className={s.average}>
              <dt>{average.above ? words.asMany : words.asFew}</dt>
              <dd>{share(average.share)}</dd>
            </div>
          )}
        </dl>
      </Tile>
      <Tile
        title={words.shotMap}
        aside={
          <span className={s.key}>
            <i data-goal="" /> {words.goal} <i data-framed="" /> {words.saved}{" "}
            <i /> {words.noGoal}
          </span>
        }
        className={s.mapTile}
      >
        <ShotMap shots={shots} read={read} onRead={setRead} />
        <p className={s.reading}>
          {reading ? (
            <ShotLine shot={reading} game={gameOf(reading)} />
          ) : (
            words.size
          )}
        </p>
      </Tile>
      <Tile
        title={words.goalMouth}
        aside={`${totals.goals}/${totals.framed} ${words.onTarget}`}
        className={s.mouthTile}
      >
        <GoalMouth shots={shots} read={read} onRead={setRead} />
      </Tile>
      <Tile
        title={words.quality}
        aside={<ChancesKey />}
        className={s.qualityTile}
      >
        <Classes
          shots={shots}
          classes={words.qualities}
          of={(shot) => {
            const at = QUALITY.findIndex((edge) => shot.xg < edge);
            return at < 0 ? QUALITY.length : at;
          }}
        />
      </Tile>
      <Tile
        title={words.minutes}
        aside={<ChancesKey />}
        className={s.minuteTile}
      >
        <Classes
          shots={shots}
          classes={["0–15", "16–30", "31–45", "46–60", "61–75", "76+"]}
          of={(shot) =>
            Math.min(5, Math.floor(Math.max(0, shot.minute - 1) / 15))
          }
        />
      </Tile>
      <Tile title={words.breakdown} className={s.filterTile}>
        <Filters shots={mine} filter={filter} onFilter={setFilter} />
      </Tile>
      <Tile
        title={words.overSeasons}
        aside={filter === "all" ? null : words.filters[filter]}
        className={s.runTile}
      >
        <FinishingRun seasons={seasons} filter={filter} current={f.season} />
      </Tile>
      <Peers
        keys={METRICS.finishing}
        {...{ profile, cohorts, ready }}
        className={s.peerTile}
      />
    </>
  );
}

/** His matches of an earlier season, read once the tab is open. */
function usePastSeason(id, season) {
  const f = useFootballData();
  const resource = useActorRead(
    f.manifest,
    "player",
    actorReadParams(f.manifest, "player", {
      id,
      season: season || f.season,
      leagues: "all",
      include: "shots",
    }),
    { enabled: Boolean(season), refreshManifest: f.refreshManifest },
  );
  const data = season ? resource.value : null;
  return useMemo(
    () =>
      data
        ? {
            id: season,
            games: scoutingGames(
              data.matches,
              (data.appearances || []).filter((row) => row.playerId === id),
              id,
            ),
          }
        : null,
    [data, season, id],
  );
}

function Supply({ scope, profile, cohorts, ready }) {
  const { words, number, share } = useWords();
  const f = useFootballData();
  const team = teamShooters(scope);
  const all = totalsOf(
    scope.flatMap((game) =>
      game.shots.filter((x) => x.team && passes("all")(x)),
    ),
  );
  const own = team.find((row) => row.mine) || totalsOf([]);
  const mine = scope.flatMap((game) => game.shots.filter((shot) => shot.mine));
  const sources = ["open", "counter", "dead"].map((key) => ({
    key,
    ...totalsOf(mine.filter(passes(key))),
  }));
  const zones = ["six", "box", "out"].map((key) => ({
    key,
    ...totalsOf(mine.filter(passes(key))),
  }));
  const most = team[0]?.xg || 1;
  const row = (parts) => {
    const list = parts.filter((part) => part.shots);
    return (
      <div className={s.shares}>
        <div className={s.shareBar}>
          {list.map((part, i) => (
            <span
              key={part.key}
              data-rank={i}
              style={{ flexGrow: part.xg || 0.001 }}
            />
          ))}
        </div>
        <ul>
          {list.map((part, i) => (
            <li key={part.key}>
              <i data-rank={i} />
              <span>{words.filters[part.key]}</span>
              <b>{own.xg ? share(part.xg / own.xg) : "–"}</b>
              <small>
                {number(part.each, 2)} {words.each}
              </small>
            </li>
          ))}
        </ul>
      </div>
    );
  };
  return (
    <>
      <Tile className={s.verdict}>
        <div className={s.headline}>
          <strong>{all.xg ? share((own.xg || 0) / all.xg) : "–"}</strong>
          <span>
            {words.ofTeam}
            <small>{words.whenPlaying}</small>
          </span>
        </div>
        <dl>
          {[
            [words.shotShare, all.shots ? share(own.shots / all.shots) : "–"],
            ["xG", number(own.xg, 1)],
            [words.teamXg, number(all.xg, 1)],
            [
              words.perMatch,
              scope.length ? number(own.xg / scope.length, 2) : "–",
            ],
          ].map(([label, value]) => (
            <div key={label}>
              <dt>{label}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
      </Tile>
      <Tile title={words.shooters} aside="xG" className={s.shootersTile}>
        <ol className={s.shooters}>
          {team.slice(0, 9).map((player) => (
            <li key={player.id} data-mine={player.mine || undefined}>
              <a href={f.href("/joueurs/", { id: player.id })}>{player.name}</a>
              <span className={s.track}>
                <span style={{ width: `${(100 * player.xg) / most}%` }} />
              </span>
              <b>{number(player.xg, 1)}</b>
              <small>
                {player.shots} {words.shots} · {player.goals} {words.goals}
              </small>
            </li>
          ))}
        </ol>
      </Tile>
      <Tile title={words.fromWhere} className={s.halfTile}>
        {row(zones)}
      </Tile>
      <Tile title={words.howChances} className={s.halfTile}>
        {row(sources)}
      </Tile>
      <Peers
        keys={METRICS.supply}
        {...{ profile, cohorts, ready }}
        className={s.supplyPeers}
      />
    </>
  );
}

/** Creating and without the ball: a list of figures, each opening its own match-by-match strip above. */
function Figures({
  keys,
  metric,
  onMetric,
  chosen,
  profile,
  cohorts,
  ready,
  zones,
}) {
  const { words, number, t, td } = useWords();
  const rows = keys.map((key) => ({
    key,
    peer: ready ? advancedMetric(profile, key, cohorts) : null,
    values: chosen ? perMatch(chosen.row, key) : null,
  }));
  return (
    <>
      <Tile
        title={words.figures}
        aside={chosen ? clubLabel(chosen.opponent.name) : words.per90}
        className={s.figuresTile}
      >
        <ul className={`${s.figures} ${chartTokens}`}>
          {rows.map(({ key, peer, values }) => (
            <li key={key}>
              <button
                type="button"
                aria-pressed={metric === key}
                onClick={() => onMetric(key)}
              >
                <span>{localizePlayerMetricShort(key, t, td, key)}</span>
                <b>
                  {chosen
                    ? number(values, key === "xa" ? 2 : 0)
                    : number(peer?.value, peer?.decimals ?? 2)}
                  {RATIOS[key] && " %"}
                </b>
                <span className={s.figureStrip}>
                  {peer && (
                    <DistributionStrip metric={peer} showLabels={false} />
                  )}
                </span>
                <em>{peer ? words.rank(peer.rank) : ""}</em>
              </button>
            </li>
          ))}
        </ul>
      </Tile>
      <div className={`${s.tile} ${s.zonesTile}`}>{zones(chosen?.row)}</div>
    </>
  );
}

/** The scouting report: every block follows the same filter and the same match. */
export default function PlayerScouting({
  id,
  profile,
  cohorts,
  ready,
  matches,
  pending,
  zones,
}) {
  const { words, number, locale, t, td } = useWords();
  // A defender is first read without the ball.
  const [part, setPart] = useState(
    profile.role?.group === "D" ? "ball" : "finishing",
  );
  const [chosen, setChosen] = useState(null);
  const [readGame, setReadGame] = useState(null);
  const [metric, setMetric] = useState({
    creating: "xa",
    ball: "recoveries",
  });
  const games = useMemo(
    () => scoutingGames(matches, profile.rows, id),
    [matches, profile.rows, id],
  );
  if (pending) return <Skeleton label={words.scouting} lines={6} />;
  if (!games.length) return <p className={s.none}>{words.none}</p>;
  const kept = games.find((game) => game.id === chosen);
  const scope = kept ? [kept] : games;
  const told = games.find((game) => game.id === readGame) || kept;
  const key = metric[part];
  const strips = {
    finishing: (game) => {
      const own = game.shots.filter((x) => x.mine && passes("all")(x));
      return {
        part: sumOf(own, (x) => x.xg),
        goals: own.filter((x) => x.goal).length,
      };
    },
    supply: (game) => {
      const team = game.shots.filter((x) => x.team && passes("all")(x));
      return {
        whole: sumOf(team, (x) => x.xg),
        part: sumOf(team, (x) => (x.mine ? x.xg : 0)),
      };
    },
  };
  const value =
    strips[part] ||
    ((game) => ({
      part: perMatch(game.row, key),
      digits: key === "xa" ? 2 : 0,
    }));
  const label = {
    finishing: words.stripFinishing,
    supply: words.stripSupply,
  }[part];
  const shown = told && value(told);
  return (
    <div className={s.root} data-part={part}>
      <div className={s.bar0}>
        <Segments
          label={words.scouting}
          value={part}
          onChange={setPart}
          items={Object.entries(words.parts)}
        />
        {kept && (
          <button
            type="button"
            className={s.clear}
            onClick={() => setChosen(null)}
          >
            <Media
              url={kept.opponent.imageUrl}
              name={kept.opponent.name}
              size={20}
              className="crest"
            />
            {clubLabel(kept.opponent.name)}
            <Icon name="close" />
          </button>
        )}
      </div>
      <Tile
        title={label || localizePlayerMetricShort(key, t, td, key)}
        aside={
          told ? (
            <>
              {formatShortIsoDate(told.match.date, locale)} ·{" "}
              {clubLabel(told.opponent.name)} {told.own.score}–
              {told.opponent.score} ·{" "}
              <b>
                {number(shown.part, shown.digits ?? 2)}
                {shown.whole != null && ` / ${number(shown.whole, 2)}`}
              </b>
            </>
          ) : (
            words.matches(games.length)
          )
        }
        className={s.stripTile}
      >
        <MatchStrip
          games={games}
          value={value}
          chosen={chosen}
          onChoose={setChosen}
          onRead={setReadGame}
        />
      </Tile>
      {part === "finishing" && (
        <Finishing {...{ games, scope, profile, cohorts, ready, id }} />
      )}
      {part === "supply" && <Supply {...{ scope, profile, cohorts, ready }} />}
      {METRICS[part] && metric[part] && (
        <Figures
          keys={METRICS[part]}
          metric={key}
          onMetric={(next) => setMetric({ ...metric, [part]: next })}
          chosen={kept}
          {...{ profile, cohorts, ready, zones }}
        />
      )}
    </div>
  );
}
