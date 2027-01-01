// Event coordinates are attacking percentages. Retain the true ordering across
// stoppage time, and assign score context BEFORE the event (especially goals).
export const sides = ["home", "away"];
export const sum = (items, key) =>
  items.reduce((a, e) => a + (Number.isFinite(e[key]) ? e[key] : 0), 0);
const threat = (items, key) =>
  items.some((e) => e[key] === null) ? null : sum(items, key);
export const bySide = (events, side) => events.filter((e) => e.side === side);
export const limits = [0, 45, 90, 105, 120];
// The event clock runs on past the end of a half before it resets at the interval.
export function stepMinute({ at, period }) {
  const end = limits[period];
  const minute = Math.floor(at / 60);
  return minute > end ? `${end}+${minute - end}` : minute;
}
export const clock = (step) =>
  `${stepMinute(step)}:${String(step.at % 60).padStart(2, "0")}`;
const cell = (x, y) =>
  Math.min(11, Math.floor(x * 0.12)) + 12 * Math.min(7, Math.floor(y * 0.08));
const box = (x, y) =>
  x >= 100 * (1 - 16.5 / 105) && Math.abs(y - 50) <= (100 * 20.16) / 68;
const third = (x) => x >= 200 / 3;
const stamp = (e) => Math.min(limits[e.period] - 0.001, e.at / 60);
const success = new Set(["tackle", "intercept", "recovery"]);

/** Added time is stamped on the last minute of its half: the minutes really played from `from` to `to`. */
export const minutesPlayed = (lens, from, to) =>
  limits.reduce(
    (total, end, period) =>
      period && from < end && to >= end
        ? total + (lens.added?.[period] ?? 0)
        : total,
    to - from,
  );
/** « 80 », and « 90+6 » where a half ends. */
export const minuteMark = (lens, minute) => {
  const extra = Math.ceil(lens.added?.[limits.indexOf(minute)] ?? 0);
  return extra ? `${minute}+${extra}` : `${minute}`;
};

const point = (n) => Number.isFinite(n) && n >= 0 && n <= 100;
const touch = (e) =>
  e?.player &&
  sides.includes(e.side) &&
  Number.isInteger(e.period) &&
  e.period >= 1 &&
  e.period <= 4 &&
  Number.isInteger(e.at) &&
  e.at >= 0 &&
  point(e.x) &&
  point(e.y);
const trace = (e) =>
  touch(e) &&
  (e.kind === "pass" || e.kind === "corner") &&
  typeof e.complete === "boolean" &&
  point(e.ex) &&
  point(e.ey);

// A player's display name is neither unique nor stable across data sources.
function recipient(e, next) {
  return trace(e) &&
    e.complete &&
    touch(next) &&
    next.side === e.side &&
    next.player !== e.player &&
    next.period === e.period &&
    !next.restart &&
    Number.isInteger(e.chain) &&
    next.chain === e.chain &&
    next.at >= e.at &&
    next.at - e.at <= 6 &&
    Math.hypot((next.x - e.ex) * 1.05, (next.y - e.ey) * 0.68) <= 10
    ? next
    : null;
}

// Keep missed attempts and successful ones without an identified receiver on
// the map. Only inferred links are counted on the directed graph.
export function passAnalysis(pack, match) {
  if (!Array.isArray(pack?.actions)) return { networks: [], traces: [] };
  const actions = pack.actions.map((e, i) => {
    const next = recipient(e, pack.actions[i + 1]);
    return {
      ...e,
      receiver: next?.player,
      to: next?.name,
      minute: stamp(e),
      progress:
        trace(e) && e.complete && !e.restart && (e.ex - e.x) * 1.05 >= 10,
    };
  });
  const traces = actions.filter(trace);
  return { networks: passing({ actions }, match), traces };
}

export function eventLens(pack) {
  if (!pack?.actions) return null;
  const byId = new Map(pack.finishes.map((f) => [f.id, f.row]));
  let h = 0,
    a = 0;
  const score = () => (h === a ? "draw" : h > a ? "home" : "away");
  const actions = pack.actions.map((e, i) => {
    const state = score();
    // Keep the action on the defender's side, credit the opponent and
    // exclude the event from attempts, xG and positive finishing value.
    const finish = byId.get(e.id);
    const ownGoal = finish?.ownGoal ? finish : null;
    const shot = ownGoal ? null : finish;
    const beneficiary = ownGoal
      ? e.side === "home"
        ? "away"
        : "home"
      : e.side;
    if (finish?.goal) beneficiary === "home" ? h++ : a++;
    const pass = e.kind === "pass" || e.kind === "corner";
    const moved = pass && e.complete && e.ex != null;
    const value = pack.surface?.[cell(e.x, e.y)];
    const gain =
      moved && pack.surface ? pack.surface[cell(e.ex, e.ey)] - value : null;
    const loss =
      e.kind === "loss" ||
      (pass && !e.complete) ||
      (e.kind === "dribble" && !e.ok);
    const win = success.has(e.kind) && e.ok;
    const next = pack.actions[i + 1];
    // No receiver field. Only retain a nearby touch within the same move.
    const receiver = recipient(e, next);
    const to = receiver?.name ?? null;
    return {
      ...e,
      ...(ownGoal && {
        kind: "ownGoal",
        ownGoal,
        onTarget: false,
        localValue: null,
      }),
      beneficiary,
      shot,
      state,
      minute: stamp(e),
      pass,
      moved,
      gain,
      xt: pack.surface ? Math.max(0, gain ?? 0) : null,
      win,
      to,
      receiver: receiver?.player,
      progress: moved && !e.restart && (e.ex - e.x) * 1.05 >= 10,
      loss,
      lost: pack.surface ? (loss ? value : 0) : null,
      entry: moved && !e.restart && !box(e.x, e.y) && box(e.ex, e.ey),
      tilt: moved && !e.restart && third(e.x) && third(e.ex),
      xg: shot?.shotXg,
    };
  });
  const length = limits[Math.max(...actions.map((a) => a.period), 2)];
  const added = limits.map(() => 0);
  for (const { period, at } of actions)
    if (period)
      added[period] = Math.max(added[period], at / 60 - limits[period]);
  const markers = [
    ...pack.markers
      .filter((e) => e.period >= 1 && e.period <= 4 && Number.isFinite(e.at))
      .map((e) => {
        // Cards and substitutions follow actions at the same clock reading.
        const last = actions.findLastIndex(
          (a) => a.period < e.period || (a.period === e.period && a.at <= e.at),
        );
        return {
          ...e,
          minute: stamp(e),
          state: actions[last + 1]?.state ?? score(),
        };
      }),
    ...actions
      .filter((e) => e.goal)
      .map((e) => ({ ...e, kind: "goal", side: e.beneficiary })),
  ];
  const finishes = pack.finishes.filter((f) => !f.row.ownGoal);
  return {
    ...pack,
    // Keep the model of the whole match even in a window with no shots.
    xgModel: finishes[0]?.row.xgModel,
    surface: pack.surface ?? null,
    actions,
    length,
    added,
    markers,
    finishes,
  };
}

export function windowOf(lens, range) {
  if (!lens) return null;
  const { mode, lo, hi } = range;
  const keep = (e) =>
    mode === "all"
      ? true
      : mode === "first"
        ? e.period === 1
        : mode === "second"
          ? e.period === 2
          : mode === "custom"
            ? e.minute >= lo && e.minute < hi
            : e.state === mode;
  const actions = lens.actions.filter(keep),
    visible = new Set(actions.map((e) => e.seq));
  const finishes = lens.finishes
    .filter((f) => visible.has(f.end.seq))
    .map((f) => ({
      ...f,
      steps: f.steps.filter((e) => visible.has(e.seq)),
      row: { ...f.row, chain: f.end.chain },
    }));
  const rows = finishes.map((f) => f.row);
  const counts = Object.fromEntries(
    sides.map((s) => [s, bySide(rows, s).length]),
  );
  const defence = actions.filter((e) => e.win);
  const blocks = new Map();
  for (const e of actions) {
    if (!blocks.has(e.chain)) blocks.set(e.chain, []);
    blocks.get(e.chain).push(e);
  }
  const shotChains = new Set(lens.finishes.map((f) => f.end.chain));
  const attacks = [];
  for (const steps of blocks.values()) {
    const side = steps.find(
      (e) => e.pass || e.shot || e.win || e.kind === "dribble",
    )?.side;
    if (!side) continue;
    const own = bySide(steps, side),
      start = own[0],
      end = own.at(-1);
    const duration = end.at - start.at;
    const distance = ((end.moved ? end.ex : end.x) - start.x) * 1.05;
    const shots = own.filter((e) => e.shot);
    const xt = threat(own, "xt");
    attacks.push({
      side,
      start,
      end,
      steps,
      shots,
      duration,
      distance,
      speed: duration > 0 ? distance / duration : null,
      xt,
      xg: sum(shots, "xg"),
      dangerous:
        !shotChains.has(start.chain) &&
        (own.some((e) => e.entry || box(e.x, e.y)) || xt >= 0.03),
    });
  }
  return {
    ...lens,
    mode,
    actions,
    defence,
    finishes,
    rows,
    counts,
    attacks,
    markers: lens.markers.filter(keep),
    lo: mode === "second" ? 45 : mode === "custom" ? lo : 0,
    hi:
      mode === "first"
        ? 45
        : mode === "second"
          ? 90
          : mode === "custom"
            ? hi
            : lens.length,
  };
}

export function windowStats(actions) {
  const successful = actions.filter((e) => e.win);
  const shots = actions.filter((e) => e.shot);
  const possessions = new Set(actions.map((e) => e.chain)).size;
  return {
    value:
      actions.length && actions.every((e) => Number.isFinite(e.localValue))
        ? sum(actions, "localValue")
        : null,
    shots: shots.length,
    xg: sum(actions, "xg"),
    passes: actions.filter((e) => e.moved).length,
    tilt: actions.filter((e) => e.tilt).length,
    xt: threat(actions, "xt"),
    entries: actions.filter((e) => e.entry).length,
    wins: successful.length,
    high: successful.filter((e) => e.x >= 200 / 3).length,
    losses: actions.filter((e) => e.loss).length,
    lost: threat(actions, "lost"),
    possessions,
  };
}

function quickRate(events) {
  const losses = [],
    wins = [];
  let total = 0;
  for (const e of events) {
    if (e.loss) total++;
    if (!Number.isFinite(e.seq)) continue;
    if (e.loss) losses.push(e);
    if (e.win) wins.push(e);
  }
  if (!total) return null;
  // A filtered match keeps sequence order. Sort only unordered inputs, never the view.
  for (const list of [wins, losses]) {
    if (list.some((e, i) => i && e.seq < list[i - 1].seq))
      list.sort((a, b) => a.seq - b.seq);
  }
  // Walk backwards. Among strictly later wins, the earliest clock in the same
  // period suffices, even if the clock goes backwards.
  const earliest = new Map();
  let next = wins.length,
    quick = 0;
  for (let i = losses.length - 1; i >= 0; i--) {
    const loss = losses[i];
    while (next && wins[next - 1].seq > loss.seq) {
      const win = wins[--next];
      if (win.at < (earliest.get(win.period) ?? Infinity))
        earliest.set(win.period, win.at);
    }
    if (earliest.get(loss.period) - loss.at <= 5) quick++;
  }
  return (100 * quick) / total;
}

export function pressStats(view, side) {
  const events = bySide(view.actions, side);
  // One first high regain per possession, even after a double intervention.
  const starts = new Map();
  for (const e of events) {
    if (e.win && third(e.x) && !starts.has(e.chain))
      starts.set(e.chain, { regain: e, shots: [] });
  }
  // Keep the order of the regains, then of their shots, when summing xG.
  for (const e of events) {
    if (!e.shot) continue;
    const start = starts.get(e.chain);
    if (start && e.seq > start.regain.seq && e.at - start.regain.at <= 10)
      start.shots.push(e);
  }
  const after = Array.from(starts.values(), (start) => start.shots);
  return {
    high: starts.size,
    finished: after.filter((a) => a.length).length,
    xg: sum(after.flat(), "xg"),
    rate: quickRate(events),
  };
}

export function pitchCells(view, danger) {
  const cells = Array.from({ length: 48 }, () => ({ home: 0, away: 0 }));
  for (const e of view.actions) {
    if (danger && !e.xt) continue;
    const x = Math.min(7, Math.floor((danger ? e.ex : e.x) * 0.08));
    const y = Math.min(5, Math.floor((danger ? e.ey : e.y) * 0.06));
    const pos = e.side === "home" ? (5 - y) * 8 + x : y * 8 + 7 - x;
    cells[pos][e.side] += danger ? e.xt : 1;
  }
  return cells;
}

const normalize = (n) =>
  (n ?? "")
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .trim();
const alias = (n) =>
  normalize(n).slice(0, 1) + "|" + normalize(n).split(" ").at(-1);
export function linkPlayers(events, roster) {
  const names = [
    ...new Set(events.flatMap((e) => [e.name, e.to]).filter(Boolean)),
  ];
  const people = new Map();
  for (const name of names) {
    const choices = roster.filter((p) => alias(p.name) === alias(name));
    const exact = choices.filter((p) => normalize(p.name) === normalize(name));
    const known =
      (exact.length === 1 ? exact[0] : null) ??
      (choices.length === 1 &&
      names.filter((n) => alias(n) === alias(name)).length === 1
        ? choices[0]
        : null);
    if (known) people.set(name, known);
  }
  return people;
}
export function passing(view, match, network, progress) {
  return sides.flatMap((side) => {
    const club = match[side],
      events = bySide(view.actions, side);
    const roster =
      network
        ?.find((n) => n.team?.id === club.id)
        ?.nodes?.map((n) => n.player) ?? [];
    const people = new Map(roster.map((p) => [p.id, p]));
    for (const e of events)
      if (touch(e) && !people.has(e.player))
        people.set(e.player, { id: e.player, name: e.name || e.player });
    const pairs = new Map(),
      locations = new Map();
    for (const e of events) {
      const from = people.get(e.player),
        to = people.get(e.receiver);
      if (!from || !to || from.id === to.id || (progress && !e.progress))
        continue;
      const key = from.id + "|" + to.id;
      const pair = pairs.get(key) ?? {
        from,
        to,
        passes: 0,
        progress: 0,
        xt: 0,
      };
      pair.passes++;
      pair.xt = pair.xt == null || e.xt == null ? null : pair.xt + e.xt;
      if (e.progress) pair.progress++;
      pairs.set(key, pair);
      for (const [player, x, y] of [
        [from, e.x, e.y],
        [to, e.ex, e.ey],
      ]) {
        const pos = locations.get(player.id) ?? { player, x: 0, y: 0, n: 0 };
        pos.x += x;
        pos.y += y;
        pos.n++;
        locations.set(player.id, pos);
      }
    }
    const nodes = [...locations.values()].map(({ player, x, y, n }) => ({
      player,
      avg_x: (1.05 * x) / n,
      avg_y: (0.68 * y) / n,
    }));
    return pairs.size
      ? [
          {
            team: club,
            estimated: true,
            nodes,
            edges: [...pairs.values()].sort((a, b) => b.xt - a.xt),
          },
        ]
      : [];
  });
}
