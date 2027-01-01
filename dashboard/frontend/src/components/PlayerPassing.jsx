"use client";
// The Passing view of the Scouting tab (Pro): every pass of his season on the pitch, and what they were.
import { useId, useMemo, useState } from "react";
import { clubLabel } from "../services/club-names.js";
import {
  COLUMNS,
  PASS_FILTERS,
  PASS_GROUPS,
  SECTORS,
  passNear,
  passRose,
  passRoutes,
  passTotals,
  passZones,
} from "../services/player-passes.js";
import { Segments } from "./UI.jsx";
import { Tile, useScoutWords } from "./PlayerScoutingParts.jsx";
import s from "./PlayerScouting.module.css";

const LENGTHS = [10, 20, 30, 40];
// Past this many passes the lines hide each other: the map opens on the main routes.
const MANY = 260;

function Lines() {
  return (
    <>
      <rect className={s.grass} width="105" height="68" />
      <path
        className={s.mown}
        d="M5.25 0V68M26.25 0V68M47.25 0V68M68.25 0V68M89.25 0V68"
        strokeWidth="10.5"
      />
      <g className={s.lines}>
        <path d="M.1.1H104.9V67.9H.1ZM52.5 0V68M0 13.84H16.5V54.16H0M0 24.84H5.5V43.16H0M105 13.84H88.5V54.16H105M105 24.84H99.5V43.16H105M16.5 26.69A9.15 9.15 0 0 1 16.5 41.31M88.5 26.69A9.15 9.15 0 0 0 88.5 41.31M43.35 34A9.15 9.15 0 0 0 61.65 34A9.15 9.15 0 0 0 43.35 34" />
      </g>
    </>
  );
}

/** A pass as a comet: a point where it starts, wide where it ends. */
function comet({ from, to, length }, wide) {
  const x = ((to.y - from.y) / (length || 1)) * wide,
    y = ((from.x - to.x) / (length || 1)) * wide;
  const at = (v) => v.toFixed(1);
  return `M${at(from.x)} ${at(from.y)}L${(to.x + x).toFixed(2)} ${(to.y + y).toFixed(2)}L${(to.x - x).toFixed(2)} ${(to.y - y).toFixed(2)}Z`;
}
function Comets({ passes, wide }) {
  const groups = [];
  for (let i = 0; i < passes.length; i += 100)
    groups.push(passes.slice(i, i + 100));
  return groups.map((group, i) => (
    <path key={i} d={group.map((p) => comet(p, wide)).join("")} />
  ));
}

// One tab stop, even for a season with thousands of passes.
function mapControl(rows, lit, onRead, description) {
  if (!rows.length) return { role: "img" };
  const index = lit ? rows.indexOf(lit) : 0;
  const last = rows.length - 1;
  return {
    role: "slider",
    tabIndex: 0,
    "aria-describedby": description,
    "aria-valuemin": 1,
    "aria-valuemax": rows.length,
    "aria-valuenow": index + 1,
    onFocus: () => onRead(rows[index]),
    onBlur: () => onRead(null),
    onKeyDown(event) {
      const { key } = event;
      let next;
      if (key === "Home") next = 0;
      else if (key === "End") next = last;
      else if (key === "ArrowRight" || key === "ArrowUp")
        next = Math.min(index + 1, last);
      else if (key === "ArrowLeft" || key === "ArrowDown")
        next = Math.max(index - 1, 0);
      else return;
      event.preventDefault();
      onRead(rows[next]);
    },
  };
}

function PassMap({ passes, lit, onRead, control }) {
  const { w } = useScoutWords();
  const few = passes.length <= 160;
  const strength = Math.max(0.16, Math.min(0.85, 9 / Math.sqrt(passes.length)));
  const drawn = useMemo(
    () => (
      <>
        <g className={s.comets} data-missed="" style={{ opacity: strength }}>
          <Comets passes={passes.filter((p) => !p.done)} wide={0.3} />
        </g>
        <g className={s.comets} style={{ opacity: strength }}>
          <Comets
            passes={passes.filter((p) => p.done && !p.assist)}
            wide={0.36}
          />
        </g>
        {few &&
          passes.map((p) => (
            <circle
              key={p.id}
              className={s.landed}
              data-missed={!p.done || undefined}
              cx={p.to.x}
              cy={p.to.y}
              r="0.75"
            />
          ))}
        <g className={s.comets} data-assist="">
          <Comets passes={passes.filter((p) => p.assist)} wide={0.55} />
          {passes
            .filter((p) => p.assist)
            .map((p) => (
              <circle key={p.id} cx={p.to.x} cy={p.to.y} r="1.05" />
            ))}
        </g>
      </>
    ),
    [passes, few, strength],
  );
  return (
    <svg
      className={s.map}
      viewBox="0 0 105 68"
      {...control}
      aria-label={w("passMap")}
      onPointerMove={(event) => {
        const box = event.currentTarget.getBoundingClientRect();
        onRead(
          passNear(passes, {
            x: ((event.clientX - box.left) / box.width) * 105,
            y: ((event.clientY - box.top) / box.height) * 68,
          }),
        );
      }}
      onPointerLeave={() => onRead(null)}
    >
      <Lines />
      {drawn}
      {lit && (
        <g className={s.comets} data-lit="">
          <path d={comet(lit, 0.6)} />
          <circle cx={lit.to.x} cy={lit.to.y} r="1.15" />
        </g>
      )}
    </svg>
  );
}

function RouteMap({ routes, lit, onRead, control }) {
  const { w } = useScoutWords();
  const most = routes[0]?.passes || 1;
  return (
    <svg
      className={s.map}
      viewBox="0 0 105 68"
      {...control}
      aria-label={w("routes")}
      onPointerLeave={() => onRead(null)}
    >
      <Lines />
      {[...routes].reverse().map((route) => {
        const { from, to, passes } = route;
        const length = Math.hypot(to.x - from.x, to.y - from.y);
        const thick = 0.5 + 2.1 * (passes / most);
        const head = 1.3 + thick;
        const turn = (Math.atan2(to.y - from.y, to.x - from.x) * 180) / Math.PI;
        return (
          <g
            key={route.id}
            className={s.route}
            data-lit={lit?.id === route.id || undefined}
            transform={`translate(${from.x} ${from.y}) rotate(${turn})`}
            style={{ "--strength": 0.35 + 0.55 * (passes / most) }}
            onPointerEnter={() => onRead(route)}
            onClick={() => onRead(route)}
          >
            <path
              d={`M0 ${-thick / 4}L${length - head} ${-thick / 2}V${-head * 0.8}L${length} 0L${length - head} ${head * 0.8}V${thick / 2}L0 ${thick / 4}Z`}
            />
          </g>
        );
      })}
    </svg>
  );
}

/** Where his passes go: a quarter of the circle is a side of the pitch, straight ahead on the right. */
function Rose({ passes }) {
  const { w, number, share } = useScoutWords();
  const rose = passRose(passes);
  const most = Math.max(1, ...rose.map((r) => r.passes));
  const half = Math.PI / SECTORS - 0.02;
  const wedge = (i, count) => {
    const r = 44 * Math.sqrt(count / most),
      at = (2 * Math.PI * i) / SECTORS;
    const point = (turn) =>
      `${(r * Math.cos(turn)).toFixed(2)} ${(r * Math.sin(turn)).toFixed(2)}`;
    return `M0 0L${point(at - half)}A${r.toFixed(2)} ${r.toFixed(2)} 0 0 1 ${point(at + half)}Z`;
  };
  return (
    <svg
      className={s.rose}
      viewBox="-52 -47 104 94"
      role="img"
      aria-label={w("directions")}
    >
      {[15, 30, 45].map((r) => (
        <circle key={r} className={s.ring} r={r} />
      ))}
      <path className={s.ahead} d="M47 -2.6L51 0L47 2.6Z" />
      {rose.map((sector, i) =>
        sector.passes ? (
          <g key={i}>
            <title>{`${number(sector.passes)} · ${share(sector.done / sector.passes)}`}</title>
            <path className={s.petal} d={wedge(i, sector.passes)} />
            {sector.done > 0 && (
              <path
                className={s.petal}
                data-done=""
                d={wedge(i, sector.done)}
              />
            )}
          </g>
        ) : null,
      )}
    </svg>
  );
}

function Zones({ passes, end, label }) {
  const { number } = useScoutWords();
  const zones = passZones(passes, end);
  const most = Math.max(...zones, 0.01);
  return (
    <figure className={s.zone}>
      <figcaption>{label}</figcaption>
      <svg viewBox="0 0 105 68" role="img" aria-label={label}>
        <rect className={s.grass} width="105" height="68" />
        {zones.map((value, i) => {
          const x = (i % COLUMNS) * 17.5,
            y = Math.floor(i / COLUMNS) * 13.6;
          return (
            <g key={i}>
              <rect
                className={s.cell}
                x={x}
                y={y}
                width="17.5"
                height="13.6"
                style={{ opacity: 0.85 * (value / most) }}
              />
              {value >= 0.04 && (
                <text
                  x={x + 8.75}
                  y={y + 8.6}
                  data-over={value / most > 0.6 || undefined}
                >
                  {number(100 * value)}
                </text>
              )}
            </g>
          );
        })}
        <g className={s.lines}>
          <path d="M.1.1H104.9V67.9H.1ZM52.5 0V68M0 13.84H16.5V54.16H0M105 13.84H88.5V54.16H105" />
        </g>
      </svg>
    </figure>
  );
}

function ByLength({ passes }) {
  const { number, share } = useScoutWords();
  const rows = [...LENGTHS, Infinity].map((edge, i) => ({
    label: i
      ? edge === Infinity
        ? `${LENGTHS[i - 1]}+`
        : `${LENGTHS[i - 1]}–${edge}`
      : `< ${edge}`,
    ...passTotals(
      passes.filter(
        (p) => p.length < edge && p.length >= (LENGTHS[i - 1] || 0),
      ),
    ),
  }));
  return (
    <ol className={s.classes}>
      {rows.map((row) => (
        <li key={row.label} title={`${number(row.done)}/${number(row.passes)}`}>
          <b>{row.passes ? share(row.share) : ""}</b>
          <span className={s.well}>
            <span style={{ height: `${100 * (row.share || 0)}%` }} />
          </span>
          <small>{row.label} m</small>
        </li>
      ))}
    </ol>
  );
}

function PassFilters({ passes, filter, onFilter }) {
  const { w, number, share } = useScoutWords();
  const total = passes.filter(PASS_FILTERS.all).length || 1;
  return (
    <div className={s.filters} data-passes="">
      <div className={s.filterHead} aria-hidden="true">
        <span />
        <span>{w("passHead")}</span>
        <span>{w("doneHead")}</span>
      </div>
      {PASS_GROUPS.map((group) => (
        <div key={group[0]}>
          {group.map((key) => {
            const row = passTotals(passes.filter(PASS_FILTERS[key]));
            if (!row.passes && key !== filter && key !== "all") return null;
            return (
              <button
                type="button"
                key={key}
                aria-pressed={filter === key}
                onClick={() => onFilter(filter === key ? "all" : key)}
                style={{ "--share": Math.min(1, row.passes / total) }}
              >
                <span>{w(`pass.${key}`)}</span>
                <b>{number(row.passes)}</b>
                <span>{row.passes ? share(row.share) : "–"}</span>
              </button>
            );
          })}
        </div>
      ))}
    </div>
  );
}

export default function PlayerPassing({
  games,
  scope,
  byMatch,
  filter,
  setFilter,
}) {
  const { w, number, share } = useScoutWords();
  const [view, setView] = useState(null);
  const [read, setRead] = useState(null);
  const description = useId();
  const mine = useMemo(
    () => scope.flatMap((game) => byMatch.get(game.id)),
    [scope, byMatch],
  );
  const passes = useMemo(
    () => mine.filter(PASS_FILTERS[filter]),
    [mine, filter],
  );
  const routes = useMemo(() => passRoutes(passes), [passes]);
  const shown = routes.length
    ? view || (passes.length > MANY ? "routes" : "each")
    : "each";
  const totals = passTotals(passes);
  const minutes = scope.reduce((sum, game) => sum + game.row.minutes, 0);
  const count = (key) => passTotals(mine.filter(PASS_FILTERS[key])).done;
  const mean = passes.length
    ? passes.reduce((sum, p) => sum + p.length, 0) / passes.length
    : null;
  // The pass or the route last pointed at, while it is still drawn.
  const lit =
    shown === "each"
      ? passes.includes(read) && read
      : routes.find((route) => route.id === read?.id);
  const control = mapControl(
    shown === "each" ? passes : routes,
    lit,
    setRead,
    description,
  );
  const game = lit?.matchId && games.find(({ id }) => id === lit.matchId);
  const kinds = lit?.matchId
    ? ["through", "cross", "long", "switched", "dead"].filter((k) => lit[k])
    : [];
  return (
    <>
      <Tile className={s.verdict}>
        <div className={s.headline}>
          <strong>{totals.share == null ? "–" : share(totals.share)}</strong>
          <span>
            {w("completed")}
            <small>
              {filter === "all" ? w("noThrow") : w(`pass.${filter}`)}
            </small>
          </span>
        </div>
        <dl>
          {[
            [w("passHead"), number(totals.passes)],
            [
              w("passes90"),
              minutes ? number((90 * totals.passes) / minutes, 1) : "–",
            ],
            [w("pass.progressive"), number(count("progressive"))],
            [w("pass.area"), number(count("area"))],
            [w("pass.key"), number(count("key"))],
            [w("assists"), number(passTotals(mine).assists)],
          ].map(([label, value]) => (
            <div key={label}>
              <dt>{label}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
      </Tile>
      <section className={`${s.tile} ${s.passTile}`}>
        <header>
          <h3>{w("passMap")}</h3>
          <Segments
            label={w("passMap")}
            value={shown}
            onChange={setView}
            items={[
              ["each", w("oneByOne")],
              ["routes", w("routes")],
            ].filter(([key]) => key === "each" || routes.length)}
          />
        </header>
        {shown === "each" ? (
          <PassMap
            passes={passes}
            lit={lit || null}
            onRead={setRead}
            control={control}
          />
        ) : (
          <RouteMap
            routes={routes}
            lit={lit}
            onRead={setRead}
            control={control}
          />
        )}
        <p
          className={s.reading}
          id={description}
          aria-live="polite"
          aria-atomic="true"
        >
          {!lit ? (
            shown === "each" ? (
              <span className={s.key}>
                <i data-goal="" /> {w("done")} <i data-missed="" />{" "}
                {w("missed")} <i data-assist="" /> {w("assist")}
              </span>
            ) : (
              w("routeKey")
            )
          ) : game ? (
            <>
              <b>{lit.minute}′</b> {clubLabel(game.opponent.name)} ·{" "}
              {number(lit.length)} m
              {kinds.map((kind) => ` · ${w(`kind.${kind}`)}`)} ·{" "}
              <b>{w(lit.assist ? "assist" : lit.done ? "done" : "missed")}</b>
            </>
          ) : (
            <>
              <b>{number(lit.passes)}</b> {w("passes")} ·{" "}
              {share(lit.done / lit.passes)} {w("completed")}
            </>
          )}
        </p>
      </section>
      <Tile title={w("breakdown")} className={s.passFilterTile}>
        <PassFilters passes={mine} filter={filter} onFilter={setFilter} />
      </Tile>
      <Tile
        title={w("directions")}
        aside={mean == null ? null : w("mean", { length: number(mean) })}
        className={s.roseTile}
      >
        <Rose passes={passes} />
      </Tile>
      <Tile title={w("zones")} aside="%" className={s.zonePair}>
        <div>
          <Zones passes={passes} end="from" label={w("starts")} />
          <Zones passes={passes} end="to" label={w("ends")} />
        </div>
      </Tile>
      <Tile title={w("byLength")} className={s.lengthTile}>
        <ByLength passes={passes} />
      </Tile>
    </>
  );
}
