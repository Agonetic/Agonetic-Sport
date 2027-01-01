"use client";
// « Comparer »: two players chosen here, their duel underneath. Without them, the ranking's closest
// pairs; with one, the players nearest to him. Failure modes: docs/FAILURE_MODES_TOOLS.md § 8.
import React, { useCallback, useState } from "react";
import "../../i18n/details-client.js";
import { useFootballData } from "../../hooks/FootballContext.jsx";
import { useI18n } from "../../i18n/I18nProvider.jsx";
import { useTools } from "../../i18n/tools.js";
import { playerPowerResource } from "../../services/ballon-dor.js";
import { closest, pairs, replaceIn, scoreGap } from "../../services/duel.js";
import {
  PLAYERS_PER_PAGE,
  readRankingPage,
  useWholeRanking,
} from "../../services/power-ranking.js";
import { again } from "../../services/again.js";
import { json, useResource } from "../../services/resources.js";
import { PlayerPicker } from "../ClubPicker.jsx";
import { ToolFailed, ToolStyles } from "../ToolView.jsx";
import PlayerComparison from "../PlayerComparison.jsx";
import { Empty, Skeleton } from "../UI.jsx";
import { Analysis, Block, Face, fmt } from "../analysis-kit.jsx";

const item = (row) =>
  row && {
    id: row.playerId,
    name: row.name,
    imageUrl: row.imageUrl,
    meta: row.team,
  };

/** Who an id of the address is, from his last match of the season. */
function useIdentity(season, id, known) {
  const wanted = Boolean(season && id && !known);
  const read = useResource(
    `player-identity:${season}:${id}`,
    () =>
      again(() =>
        json(
          "/api/read/player?" +
            new URLSearchParams({
              season,
              player: id,
              leagues: "all",
              limit: "1",
            }),
        ),
      ).then(
        (body) => body.data?.appearances?.[0] || null,
        () => null,
      ),
    wanted,
  );
  return known || (id && { id, name: "…", ...item(read.value) }) || undefined;
}

async function neighbours(season, { id, role, roleRank, universe }, signal) {
  const read = (page) =>
    readRankingPage(season, { role, page, universe }, signal);
  const page = Math.ceil(roleRank / PLAYERS_PER_PAGE);
  const first = await read(page);
  const me = first?.rows.find((row) => row.playerId === id);
  if (!me) return [];
  const gap = (row) => scoreGap(row, me);
  const last = Math.ceil(first.total / PLAYERS_PER_PAGE);
  let low = page,
    high = page,
    rows = first.rows;
  for (;;) {
    const best = closest(rows, id, 10);
    const limit = best.length < 10 ? Infinity : Math.max(...best.map(gap));
    // Scores decrease with rank. At an equal distance the earlier rank wins.
    // Provisional players can leave a whole page without a suggestion.
    let next;
    if (low > 1 && gap(rows[0]) <= limit) next = --low;
    else if (high < last && gap(rows.at(-1)) < limit) next = ++high;
    else return best;
    const more = await read(next);
    if (
      !more?.rows.length ||
      more.total !== first.total ||
      more.method?.computedAt !== first.method?.computedAt ||
      more.method?.version !== first.method?.version
    )
      throw new Error("Ranking changed");
    rows = next < page ? [...more.rows, ...rows] : [...rows, ...more.rows];
  }
}

export default function PlayerCompare({ ids }) {
  const f = useFootballData();
  const { t } = useI18n();
  const { tl, ready, failed, retry } = useTools();
  // A player picked here is known at once; one named by the address is read.
  const [picked, setPicked] = useState({});
  const slots = [
    useIdentity(f.season, ids[0], picked[ids[0]]),
    useIdentity(f.season, ids[1], picked[ids[1]]),
  ];
  const single = ids.length === 1;
  const rank = useResource(
    ...playerPowerResource(f.season, ids[0]),
    single && !!f.season,
  );
  const one = rank.value;
  const ranked = !!(one?.role && one.roleRank);
  const top = useWholeRanking(single ? "" : f.season);
  const peers = useResource(
    `power-ranking:near:${f.season}:${ids[0]}:${one?.universe}:${one?.role}:${one?.roleRank}`,
    ({ signal }) => neighbours(f.season, one, signal),
    ranked,
  );
  const select = useCallback(
    (index, player) => {
      setPicked((known) => ({ ...known, [player.id]: player }));
      const url = new URL(window.location.href);
      url.searchParams.set("playersView", "compare");
      url.searchParams.set(
        "duel",
        (Array.isArray(index) ? index : replaceIn(ids, index, player.id)).join(
          ",",
        ),
      );
      window.history.replaceState(null, "", url);
    },
    [ids],
  );
  const near = peers.value || [];
  const couples = ids.length ? [] : pairs(top.value?.rows, 10);
  const read = single ? (ranked ? peers : rank) : top;
  const suggested = (
    single
      ? near
      : (top.value?.rows || []).filter((r) => !r.provisional).slice(0, 8)
  ).map(item);
  return (
    <>
      <ToolStyles />
      <div className="tool-pickers">
        {ready &&
          ["duel.first", "duel.second"].map((label, i) => (
            <PlayerPicker
              key={label}
              label={tl(label)}
              value={slots[i]}
              exclude={ids[1 - i]}
              suggestions={suggested.filter((p) => !ids.includes(p.id))}
              onSelect={(player) => select(i, player)}
            />
          ))}
      </div>
      {failed && <ToolFailed onRetry={retry} />}
      {ids.length >= 2 ? (
        <PlayerComparison key={ids.join()} ids={ids} />
      ) : (
        <Analysis data-compare-start="">
          <Block
            id="compare-ideas"
            title={
              ids.length
                ? tl("duel.against", { player: slots[0].name })
                : tl("duel.close")
            }
          >
            {read.loading ? (
              <Skeleton label={t("ui.loading")} lines={6} />
            ) : read.error ? (
              <ToolFailed onRetry={read.retry} />
            ) : !near.length && !couples.length ? (
              <Empty>{t("ui.noData")}</Empty>
            ) : (
              <div className="an-rows tool-ideas">
                {near.map((row) => (
                  <button
                    type="button"
                    className="an-row"
                    key={row.playerId}
                    onClick={() => select(1, item(row))}
                  >
                    <Face name={row.name} url={row.imageUrl} />
                    <span>
                      <strong className="an-cut">{row.name}</strong>
                      <small className="an-cut">{row.team}</small>
                    </span>
                    <output>{fmt(row.score, 1)}</output>
                  </button>
                ))}
                {couples.map(([a, b]) => (
                  <button
                    type="button"
                    className="an-row"
                    data-pair=""
                    key={a.playerId}
                    aria-label={`${a.name}, ${b.name}`}
                    onClick={() => {
                      setPicked({
                        [a.playerId]: item(a),
                        [b.playerId]: item(b),
                      });
                      select([a.playerId, b.playerId], item(a));
                    }}
                  >
                    <Face name={a.name} url={a.imageUrl} />
                    <strong className="an-cut">{a.name}</strong>
                    <output>
                      {fmt(a.score, 1)} – {fmt(b.score, 1)}
                    </output>
                    <strong className="an-cut">{b.name}</strong>
                    <Face name={b.name} url={b.imageUrl} />
                  </button>
                ))}
              </div>
            )}
          </Block>
        </Analysis>
      )}
    </>
  );
}
