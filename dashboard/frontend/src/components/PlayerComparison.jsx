"use client";
import React, { lazy, Suspense, useMemo, useState } from "react";
import { useFootball } from "../hooks/FootballContext.jsx";
import { useResearch } from "../hooks/ResearchContext.jsx";
import {
  aggregateSeason,
  aggregateSeasonPlayers,
  finishedAppearances,
} from "../services/season-player.js";
import { matchContext } from "../services/duel-impact.js";
import { playerDirectoryScope } from "../services/player-directory.js";
import { EMPTY_ADVANCED } from "../services/advanced-filters.js";
import {
  buildCohorts,
  displayMetricPercentile,
  median,
  METRIC_PRESETS,
  metricPercentile,
  profileValue,
  rankMetric,
  SCOUT_METRICS,
} from "../services/scouting.js";
import {
  comparisonKey,
  DEFAULT_SAMPLE,
  playerSelection,
} from "../services/research-storage.js";
import {
  loadPlayerSeason,
  playerRoutes,
} from "../services/scouting-history.js";
import { primeHeldResource, useResource } from "../services/resources.js";
import { peerNeeds } from "../services/comparison-peers.js";
import {
  compactGeneration,
  compactQuery,
  compactScope,
  playerReadParams,
  readCompactPages,
  supportsCompactRead,
} from "../services/compact-reads.js";
import { isNumber } from "../services/format.js";
import { usePlayerPower } from "../services/ballon-dor.js";
import {
  EUROPE_FOCUS,
  europeFocusIds,
} from "../../../shared/competition-scope.js";
import { AsyncState, Empty, Media, Modal } from "./UI.jsx";
import { MetricInfo, MetricPicker } from "./ResearchUI.jsx";
import PlayerDuelBoard, {
  OVERVIEW_RANKS,
  OVERVIEW_STATS,
} from "./PlayerDuelBoard.jsx";
import { REPORT_MINUTES } from "../services/directory-report.js";
import Icon from "./Icon.jsx";
import { duelStyles } from "./duel-board-styles.js";
import c from "./PlayerComparison.module.css";
import { CompetitionPicker } from "./CompetitionPicker.jsx";
import SelectPill from "./SelectPill.jsx";
import SeasonSelect from "./SeasonSelect.jsx";
import { useAccess } from "../hooks/useAccess.js";
import { openKeys, publicSample } from "../services/public-half.js";
import { useI18n } from "../i18n/I18nProvider.jsx";
import {
  localizeMetricLabel,
  localizeMetricPreset,
  localizePositionBucket,
} from "../i18n/domain.js";
import {
  formatLocalizedNumber,
  localizePlayerMetricShort,
} from "../i18n/details-client.js";

const COLORS = ["#3b8eff", "#bc8a37", "#a579df", "#dc6d7a"];

/**
 * `own`: the same players, read alone (`includePeers: false`): their role and minutes narrow what is read of the others
 * (comparison-peers.js) to those with `minMinutes` or more. Without it, everyone is read.
 */
export async function comparisonSamples(
  f,
  entries,
  { signal, includePeers = true, own = null, minMinutes = 0 } = {},
) {
  const routing = await playerRoutes(
      f.manifest,
      { players: entries.map((entry) => entry.id) },
      fetch,
      { signal },
    ),
    europe = entries.some((entry) => entry.scope.focus === "europe")
      ? europeFocusIds(f.manifest)
      : null,
    cohorts = new Map(),
    needs = own
      ? peerNeeds(
          f.manifest,
          own.map((item) => ({
            scope: item.cohortScope,
            group: item.profile.role?.group,
            minutes: item.profile.minutes,
          })),
          minMinutes,
        )
      : [];
  return Promise.all(
    entries.map(async (entry, index) => {
      const available = routing.routes[entry.id]?.[entry.season] || [],
        selectedIds = available.filter(
          (id) =>
            (entry.scope.league === "all" || entry.scope.league === id) &&
            (!entry.scope.leagues?.length ||
              entry.scope.leagues.includes(id)) &&
            (entry.scope.focus !== "europe" || europe.has(id)),
        ),
        context = {
          ...EMPTY_ADVANCED,
          role: entry.scope.role,
          venue: entry.scope.venue,
          result: entry.scope.result,
          from: entry.scope.from,
          to: entry.scope.to,
        },
        cohortScope = JSON.stringify([
          entry.season,
          [...selectedIds].sort(),
          context,
        ]),
        empty = {
          ...entry,
          profile: { ...aggregateSeason([], entry.id), name: entry.name },
          profiles: [],
          available,
        };
      if (!selectedIds.length) return empty;
      // The inline directory table only needs the selected players. Retain the
      // full cohort for medians and percentiles in the comparison dialog.
      if (
        supportsCompactRead(f.manifest, "players") &&
        (includePeers || !supportsCompactRead(f.manifest, "player"))
      ) {
        const read = (need) => {
          const params = {
              ...playerReadParams(
                {
                  manifest: f.manifest,
                  season: entry.season,
                  focus: entry.scope.focus,
                  filters: {
                    league: "all",
                    leagues: selectedIds,
                    query: "",
                    minutes: 0,
                    basis: "total",
                    match: "all",
                    advanced: context,
                  },
                },
                {
                  cohort: true,
                  limit: 100,
                  minTotalMinutes: need?.minTotalMinutes,
                },
              ),
              ...need?.role,
              leagues: compactScope(selectedIds),
            },
            key = compactQuery(params);
          if (!cohorts.has(key))
            cohorts.set(
              key,
              readCompactPages("players", params, { signal }).then((value) =>
                value.pages.flatMap((page) =>
                  page.players.map((row) => row.profile),
                ),
              ),
            );
          return cohorts.get(key);
        };
        const himself = (profile) => profile.id === entry.id,
          need = needs[index];
        let profiles = await read(need),
          profile = profiles.find(himself);
        // His peers are those of the role the API gives him: found under another, or not at all, everyone is read.
        if (need && profile?.role?.group !== own[index].profile.role.group) {
          profiles = await read(null);
          profile = profiles.find(himself);
        }
        return {
          ...entry,
          profile: profile || empty.profile,
          profiles,
          cohortScope,
          available,
          // In one order whoever is read: the names are shown where they differ from the other player's.
          competitionNames: [
            ...new Set(profiles.flatMap((peer) => peer.leagues || [])),
          ].sort(),
        };
      }
      const loaded = new Set(
          f.data.competitions.map((competition) => competition.id),
        ),
        canReuse =
          !f.compactMode &&
          entry.season === f.season &&
          selectedIds.every((id) => loaded.has(id)),
        data = canReuse
          ? f.data
          : (
              await loadPlayerSeason(
                f.manifest,
                entry.id,
                entry.season,
                "all",
                { routes: { [entry.id]: { [entry.season]: selectedIds } } },
                { signal },
              )
            ).data;
      if (!data) return empty;
      const matchIndex = new Map(
        [...(data.fixtures || []), ...data.matches].map((match) => [
          match.id,
          match,
        ]),
      );
      const scoped = playerDirectoryScope(
          data.appearances.filter(
            (row) =>
              (includePeers || row.playerId === entry.id) &&
              selectedIds.includes(row.leagueId),
          ),
          entry.season,
          {
            league: entry.scope.league,
            query: "",
            minutes: 0,
            match: "all",
            advanced: context,
          },
          matchIndex,
        ),
        // The compared season counts finished matches, reused or loaded alike (VI-23 stage 7, §16.1).
        rows = finishedAppearances(data, scoped),
        profiles = aggregateSeasonPlayers(rows);
      return {
        ...entry,
        profile:
          profiles.find((profile) => profile.id === entry.id) || empty.profile,
        profiles,
        available,
        cohortScope,
        gameRows: aggregateSeason(rows, entry.id).rows.map((row) => ({
          ...row,
          ...matchContext(row, matchIndex.get(row.matchId)),
        })),
        competitionNames: [...new Set(rows.map((row) => row.league))],
      };
    }),
  );
}

const DuelTruth = lazy(() => import("./DuelTruth.jsx"));
const BASE_KEYS = [
  ["perMatch", "player.cmp.basis.perMatch"],
  ["per90", "player.cmp.basis.per90"],
  ["total", "player.cmp.basis.total"],
  ["centiles", "player.cmp.basis.centiles"],
];

/** A player's card: who, which season and competitions, his matches, minutes and note. */
function PlayerCard({
  entry,
  replaces,
  index,
  sample,
  seasons,
  competitions,
  onChange,
  onRemove,
  settingsOnly,
}) {
  const { t, td, locale } = useI18n();
  const profile = sample?.profile;
  const power = usePlayerPower(entry.season, entry.id);
  const vegaScore =
    power?.score != null && Number.isFinite(power.score)
      ? Math.round(power.score)
      : null;
  return (
    <article
      className={c.card}
      style={{ "--c": COLORS[index % 4] }}
      data-comparison-player={settingsOnly ? undefined : entry.id}
    >
      <div className={c.identity}>
        <Media
          name={entry.name}
          url={entry.imageUrl}
          className={`crest ${c.avatar}`}
        />
        <span>
          <strong>
            {entry.name}
            {replaces && (
              <span className={c.tag}>{td("player.cmp.toReplace")}</span>
            )}
          </strong>
          <small>
            {[
              profile?.role?.label &&
                localizePositionBucket(profile.role.label, t),
              profile?.teams?.[0],
            ]
              .filter(Boolean)
              .join(" · ")}
          </small>
        </span>
      </div>
      {onRemove && (
        <button
          type="button"
          className={c.remove}
          aria-label={td("player.cmp.removeCardAria", {
            name: entry.name,
            season: entry.season,
          })}
          onClick={onRemove}
        >
          ×
        </button>
      )}
      <div className={c.picks}>
        <SeasonSelect
          label={td("player.cmp.seasonOf", {
            name: entry.name,
            index: index + 1,
          })}
          value={entry.season}
          seasons={seasons}
          onChange={(season) => onChange({ season, scope: DEFAULT_SAMPLE })}
        />
        <CompetitionPicker
          label={td("player.cmp.compOf", {
            name: entry.name,
            index: index + 1,
          })}
          topEurope
          value={
            entry.scope.leagues?.length === 1
              ? entry.scope.leagues[0]
              : entry.scope.league === "all" && entry.scope.focus === "europe"
                ? "europe"
                : entry.scope.league
          }
          competitions={competitions}
          summary={
            entry.scope.leagues?.length > 1
              ? td("player.cmp.multiComps", {
                  count: entry.scope.leagues.length,
                })
              : undefined
          }
          onChange={(league) =>
            onChange({
              scope: {
                ...entry.scope,
                league: league === "europe" ? "all" : league,
                focus: league === "europe" ? "europe" : "all",
                leagues: [],
              },
            })
          }
        />
      </div>
      <dl className={c.facts}>
        <div>
          <dt>{td("player.tab.games")}</dt>
          <dd>
            {profile
              ? formatLocalizedNumber(
                  profileValue(profile, "matches"),
                  0,
                  locale,
                )
              : "—"}
          </dd>
        </div>
        <div>
          <dt>{t("report.minutes")}</dt>
          <dd>
            {profile
              ? formatLocalizedNumber(
                  profileValue(profile, "minutes"),
                  0,
                  locale,
                )
              : "—"}
          </dd>
        </div>
        <div>
          <dt>{t("players.colVegaScore")}</dt>
          <dd>
            {vegaScore != null
              ? formatLocalizedNumber(vegaScore, 0, locale)
              : "—"}
          </dd>
        </div>
      </dl>
    </article>
  );
}

/** Centiles among each player's role on the chosen axes; an axis read on hover, focus or tap. */
export function ComparisonRadar({
  keys,
  samples,
  centiles,
  withMedian,
  active,
  onActive,
}) {
  const { t, td } = useI18n();
  const W = 460,
    H = 360,
    cx = 230,
    cy = 185,
    R = 125,
    n = keys.length;
  const at = (i, v) => {
    const a = -Math.PI / 2 + (i * 2 * Math.PI) / n;
    return [cx + Math.cos(a) * R * (v / 100), cy + Math.sin(a) * R * (v / 100)];
  };
  const ring = (k) => keys.map((_, i) => at(i, k)).join(" ");
  return (
    <figure className={c.radar} data-comparison-radar="">
      <svg
        viewBox={`0 0 ${W} ${H}`}
        role="img"
        aria-label={td("player.cmp.radarAria")}
      >
        {[25, 50, 75, 100].map((k) => (
          <polygon key={k} className={c.grid} points={ring(k)} />
        ))}
        {withMedian && <polygon className={c.median} points={ring(50)} />}
        {samples.map((_, i) => {
          const color = COLORS[i % 4];
          const points = keys.map((key, j) =>
            centiles[i][key] == null ? null : at(j, centiles[i][key]),
          );
          return points.every(Boolean) ? (
            <polygon
              key={i}
              points={points.join(" ")}
              style={{ "--c": color }}
              className={c.series}
            />
          ) : (
            points.map(
              (p, j) =>
                p && <circle key={j} cx={p[0]} cy={p[1]} r="3" fill={color} />,
            )
          );
        })}
        {keys.map((key, i) => {
          const [x, y] = at(i, 122);
          const on = active === key;
          const fullLabel = localizeMetricLabel(
            key,
            t,
            SCOUT_METRICS[key].label,
          );
          const shortLabel = localizePlayerMetricShort(
            key,
            t,
            td,
            SCOUT_METRICS[key].short || fullLabel.split(" · ")[0],
          );
          return (
            <g
              key={key}
              className={`${c.axis} ${on ? c.axisOn : ""}`}
              tabIndex={0}
              role="button"
              aria-pressed={on}
              aria-label={`${fullLabel} : ${samples.map((sample, n) => `${sample.name} ${centiles[n][key] ?? "—"}`).join(", ")}`}
              data-radar-axis={key}
              // As the « i » (Hint.jsx): a finger's tap would open it before its click, which then closed it.
              onPointerEnter={(event) =>
                event.pointerType === "mouse" && onActive(key)
              }
              onFocus={(event) =>
                event.currentTarget.matches(":focus-visible") && onActive(key)
              }
              onClick={() => onActive(on ? null : key)}
            >
              <text x={x} y={y + 4} textAnchor="middle">
                {shortLabel}
              </text>
              {on && (
                <text x={x} y={y + 19} textAnchor="middle">
                  {samples.map((sample, n) => (
                    <tspan
                      key={n}
                      dx={n ? 6 : 0}
                      style={{ fill: COLORS[n % 4] }}
                    >
                      {centiles[n][key] ?? "—"}
                    </tspan>
                  ))}
                </text>
              )}
            </g>
          );
        })}
      </svg>
    </figure>
  );
}

function ComparisonContent({
  samples,
  reference,
  basis,
  keys,
  withMedian,
  minMinutes,
  duel,
  active,
  onActive,
}) {
  const { t, td, locale } = useI18n();
  const everyFigure = useAccess("playerStats") === "open";
  const cohorts = useMemo(() => {
    // The same compact read gives several players the very same profiles.
    const byProfiles = new Map();
    return samples.map(({ profiles }) => {
      if (!byProfiles.has(profiles))
        byProfiles.set(profiles, buildCohorts(profiles, minMinutes));
      return byProfiles.get(profiles);
    });
  }, [samples, minMinutes]);
  const paired = Boolean(duel);
  const tableMedians = useMemo(() => {
    // Hiding the markers still leaves the medians in the scale of the bars.
    // The two-player board has no such bars: its detail reads advancedMetric.
    if (paired) return [];
    return keys.map((key) => {
      const byGroup = new Map();
      return samples.map(({ profile }, i) => {
        if (basis === "centiles") return 50;
        const group = cohorts[i].groups.get(profile.role?.group);
        if (!group) return null;
        if (!byGroup.has(group)) {
          const distribution = group.distributions[key] || [];
          const values = group.profiles
            .filter(
              (p) => metricPercentile(p, key, cohorts[i], distribution) != null,
            )
            .map((p) => profileValue(p, key, basis));
          byGroup.set(group, median(values));
        }
        return byGroup.get(group);
      });
    });
  }, [paired, keys, samples, cohorts, basis]);
  // The duel also displays ranks outside the totals. Reuse each requested
  // metric until the players or the minimum playing time change.
  const metric = useMemo(() => {
    const ranks = samples.map(() => Object.create(null));
    return (i, key) =>
      (ranks[i][key] ??= rankMetric(samples[i].profile, key, cohorts[i]));
  }, [samples, cohorts]);
  const rank = (i, key) =>
    displayMetricPercentile(key, metric(i, key).percentile);
  const value = (item, i, key) =>
    basis === "centiles"
      ? rank(i, key)
      : profileValue(item.profile, key, basis);
  const precision = (key) =>
    basis === "centiles"
      ? 0
      : SCOUT_METRICS[key].ratio
        ? 1
        : basis === "total"
          ? (SCOUT_METRICS[key].decimals ?? 0)
          : 2;
  const centiles =
    !duel &&
    samples.map((_, i) =>
      Object.fromEntries(keys.map((key) => [key, rank(i, key)])),
    );
  const rows = keys.map((key, index) => {
    const values = samples.map((item, i) => value(item, i, key));
    const medians = tableMedians[index] || [];
    const counts = samples.map((_, i) => metric(i, key).count);
    const inverse = basis !== "centiles" && SCOUT_METRICS[key].lowerIsBetter;
    const ordered = values
      .map((v, i) => ({ v, i }))
      .filter(({ v }) => isNumber(v))
      .sort((a, b) => (inverse ? a.v - b.v : b.v - a.v));
    // Display a gap that reconciles with the precision of the two visible values.
    const shown = (n) =>
      Number(
        formatLocalizedNumber(n, precision(key), "en").replaceAll(",", ""),
      );
    const gap =
      ordered.length > 1
        ? Math.abs(shown(ordered[0].v) - shown(ordered[1].v))
        : 0;
    const best = gap ? ordered[0].i : -1;
    const scale = [0, ...values, ...medians].filter(isNumber);
    const min = Math.min(...scale) * 1.1;
    const range = Math.max(...scale) * 1.1 - min || 1;
    const width = (v) => `${isNumber(v) ? (100 * (v - min)) / range : 0}%`;
    return { key, values, medians, best, gap, width, counts };
  });
  const leads = rows.filter((row) => row.best >= 0);
  const table = !duel && (
    <div className={c.tableWrap}>
      <table className={c.table}>
        <caption className="sr-only">{td("player.cmp.tableCaption")}</caption>
        <thead>
          <tr>
            <th scope="col">{td("player.stats.colIndicator")}</th>
            {samples.map((item, i) => (
              <th scope="col" key={i}>
                <span className={c.dot} style={{ "--c": COLORS[i % 4] }} />
                {item.name}
                <small>{item.season}</small>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map(({ key, values, medians, best, width }) => (
            <tr
              key={key}
              className={active === key ? c.rowOn : ""}
              data-comparison-row={key}
            >
              <th scope="row">
                {localizeMetricLabel(key, t, SCOUT_METRICS[key].label)}
                <MetricInfo metric={key} />
              </th>
              {samples.map((item, i) => {
                const result = metric(i, key);
                const v = values[i];
                const delta =
                  reference >= 0 &&
                  i !== reference &&
                  isNumber(v) &&
                  isNumber(values[reference])
                    ? v - values[reference]
                    : null;
                return (
                  <td key={i}>
                    <div
                      className={`${c.cell} ${i === best ? c.best : ""}`}
                      style={{ "--c": COLORS[i % 4] }}
                    >
                      <span className={c.value}>
                        <b>
                          {formatLocalizedNumber(v, precision(key), locale, {
                            unit:
                              SCOUT_METRICS[key].unit && basis !== "centiles"
                                ? SCOUT_METRICS[key].unit
                                : "",
                          })}
                        </b>
                        {delta !== null && (
                          <span className={delta >= 0 ? c.up : c.down}>
                            {delta >= 0 ? "+" : "−"}
                            {formatLocalizedNumber(
                              Math.abs(delta),
                              precision(key),
                              locale,
                            )}
                          </span>
                        )}
                        {result.count < item.profile.matches && (
                          <span
                            className={c.warn}
                            title={td("player.cmp.matchesWithMeasure")}
                          >
                            ⚠ {result.count}/{item.profile.matches}
                          </span>
                        )}
                      </span>
                      <span
                        className={c.bar}
                        style={{
                          "--w": width(v),
                          "--m": width(medians[i]),
                        }}
                        title={
                          withMedian
                            ? td("player.cmp.medianTooltip", {
                                median: formatLocalizedNumber(
                                  medians[i],
                                  precision(key),
                                  locale,
                                ),
                                peers: formatLocalizedNumber(
                                  result.peers,
                                  0,
                                  locale,
                                ),
                              })
                            : undefined
                        }
                      >
                        <i />
                        {withMedian && isNumber(medians[i]) && <u />}
                      </span>
                    </div>
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
  return (
    <>
      {duel ? (
        <PlayerDuelBoard
          {...duel}
          samples={samples}
          cohorts={cohorts}
          rank={rank}
          rankKeys={
            duel.preset === "overview"
              ? openKeys(OVERVIEW_RANKS, everyFigure)
              : keys
          }
          rows={rows}
          precision={precision}
          active={active}
          onActive={onActive}
          withMedian={withMedian}
          minMinutes={minMinutes}
          basis={basis}
        >
          <Suspense fallback={null}>
            <DuelTruth samples={samples} />
          </Suspense>
        </PlayerDuelBoard>
      ) : (
        keys.length >= 3 && (
          <div className={c.overview}>
            <ComparisonRadar
              keys={keys}
              samples={samples}
              centiles={centiles}
              withMedian={withMedian}
              active={active}
              onActive={onActive}
            />
            <div className={c.leads}>
              <h3>{td("player.cmp.whoLeads")}</h3>
              {leads.map(({ key, gap, best }) => {
                return (
                  <button
                    key={key}
                    type="button"
                    className={`${c.lead} ${active === key ? c.leadOn : ""}`}
                    style={{ "--c": COLORS[best % 4] }}
                    onClick={() => onActive(active === key ? null : key)}
                    data-comparison-lead={key}
                  >
                    <span>
                      {localizeMetricLabel(key, t, SCOUT_METRICS[key].label)}
                    </span>
                    <span className={c.who}>
                      <span className={c.dot} />
                      {samples[best].name}
                    </span>
                    <em>
                      +{formatLocalizedNumber(gap, precision(key), locale)}
                    </em>
                  </button>
                );
              })}
            </div>
          </div>
        )
      )}
      {table}
    </>
  );
}

export default function PlayerComparison({ onClose, ids }) {
  const f = useFootball(),
    r = useResearch(),
    { t, td } = useI18n();
  const [preview, setPreview] = useState(null);
  const [previewKeys, setPreviewKeys] = useState(METRIC_PRESETS.overview.keys);
  const everyFigure = useAccess("playerStats") === "open";
  const kept = ids
    ? (preview ?? ids.map((id) => playerSelection({ id }, f)))
    : r.data.comparison;
  // A player saved with a period or a context: his whole season, without the plan that opens them.
  const baseEntries = everyFigure
    ? kept
    : kept.map((entry) => ({ ...entry, scope: publicSample(entry.scope) }));
  const paired = baseEntries.length === 2;
  const [leagues, setLeagues] = useState(null);
  const entries =
    paired && leagues
      ? baseEntries.map((item, i) => ({
          ...item,
          scope: {
            ...item.scope,
            league: leagues[i],
            leagues: [],
            focus: "all",
          },
        }))
      : baseEntries;
  const [basis, setBasis] = useState(
      paired ? "total" : f.filters.basis || "perMatch",
    ),
    [withMedian, setWithMedian] = useState(true),
    [minMinutes, setMinMinutes] = useState(paired ? REPORT_MINUTES : 450),
    [openedAt] = useState(minMinutes),
    [settings, setSettings] = useState(false),
    [active, setActive] = useState(null);
  const chosen = ids ? previewKeys : r.data.settings.comparisonMetrics;
  // A highlight leaves the axes unchanged. Keep their list so the table
  // doesn't scan every peer again for the same medians.
  const keys = useMemo(() => {
    const open = openKeys(chosen, everyFigure);
    return open.length ? open : openKeys(OVERVIEW_STATS, everyFigure);
  }, [chosen, everyFigure]);
  const setKeys = (comparisonMetrics) => {
    setActive(null);
    if (ids) setPreviewKeys(comparisonMetrics);
    else r.setSettings({ comparisonMetrics });
  };
  // Expanding the catalogue replaces the client mid-read. The same
  // published groups and match logs still belong to this selection, even
  // for three or four players. Local data can come from the client itself.
  const groups = supportsCompactRead(f.manifest, "players");
  const compactReads = groups && supportsCompactRead(f.manifest, "player");
  const compactPair = paired && compactReads;
  const generation = f.compactMode && groups && compactGeneration(f.manifest);
  const source = generation
    ? JSON.stringify([
        generation,
        f.manifest.depth,
        f.manifest.explicitPublication,
        compactReads,
      ])
    : "client:" + f.client.id;
  const selection = [
    source,
    f.manifest?.depth,
    ...entries.map(comparisonKey),
  ].join("|");
  // Their own matches: the role and minutes that narrow what is read of the others, then the duel's match by match.
  const ownKey = `duel-games:${selection}`;
  const readOwn = ({ signal }) =>
    comparisonSamples(f, entries, { signal, includePeers: false });
  // The peers read count from the minutes the comparison opens on. Asked for less, their role is read whole.
  const readFrom = compactReads && minMinutes < openedAt ? 0 : openedAt;
  const resource = useResource(
    `comparison:${selection}:${readFrom}`,
    async ({ signal }) => {
      const own = compactReads
        ? await primeHeldResource(ownKey, readOwn, { signal }).catch(() => null)
        : null;
      signal.throwIfAborted();
      const samples = await comparisonSamples(f, entries, {
        signal,
        own,
        minMinutes: readFrom,
      });
      return samples.map((item) => ({
        ...item,
        name: item.name || item.profile.name || item.id,
        imageUrl: item.imageUrl || item.profile.imageUrl,
      }));
    },
    entries.length >= 2,
  );
  // Cohort responses omit match logs: the two actors' own come from their read
  // alone, with the same competition and appearance filters.
  const ownRead = useResource(ownKey, readOwn, compactPair);
  const gameRows = useMemo(
    () => ownRead.value?.map((item) => item.gameRows || []),
    [ownRead.value],
  );
  const gameLogs = { ...ownRead, value: gameRows };
  const change = (index, patch) => {
    setLeagues(null);
    if (ids)
      setPreview(
        entries.map((entry, i) =>
          i === index
            ? {
                ...entry,
                name: resource.value?.[i]?.name || entry.name,
                imageUrl: resource.value?.[i]?.imageUrl || entry.imageUrl,
                ...patch,
              }
            : entry,
        ),
      );
    else {
      const key = comparisonKey(kept[index]);
      r.update((previous) => ({
        ...previous,
        comparison: previous.comparison.map((item) =>
          comparisonKey(item) === key ? { ...item, ...patch } : item,
        ),
      }));
    }
  };
  const preset = Object.entries(METRIC_PRESETS).find(
    ([, item]) =>
      item.keys.length === chosen.length &&
      item.keys.every((key, i) => key === chosen[i]),
  )?.[0];
  const competitionsOf = (i, entry) =>
    (resource.value?.[i]?.available || [entry.scope.league])
      .filter((id) => id !== "all")
      .map((id) => ({
        id,
        name: td("player.cmp.archivedComp"),
        ...f.manifest.seasons
          .flatMap((s) => s.chunks.flatMap((chunk) => chunk.competitions || []))
          .find((item) => item.id === id),
      }));
  const scopeName = (entry, i) => {
    const { league, leagues, focus } = entry.scope;
    if (leagues?.length > 1)
      return td("player.cmp.multiComps", { count: leagues.length });
    const id = leagues?.[0] || league;
    if (id !== "all")
      return (
        competitionsOf(i, entry).find((c) => c.id === id)?.name ||
        td("player.cmp.archivedComp")
      );
    return focus === "europe" ? t("home.top7Europe") : t("nav.allCompetitions");
  };
  const domesticIds = resource.value?.map(
    ({ available }) =>
      EUROPE_FOCUS.find((c) => c.country !== "UEFA" && available.includes(c.id))
        ?.id,
  );
  const canSwitch =
    paired &&
    baseEntries.every(
      (entry) =>
        entry.scope.league === "all" &&
        !entry.scope.leagues?.length &&
        entry.scope.focus === baseEntries[0].scope.focus,
    ) &&
    domesticIds?.every(Boolean);
  const title = td("player.cmp.modalTitle");
  const season = [...new Set(entries.map((item) => item.season))].join(" · ");
  const options = paired && (
    <button
      className="pc-action"
      type="button"
      data-duel-options=""
      aria-label={t("directory.filters")}
      aria-expanded={settings}
      onClick={() => {
        setSettings(true);
      }}
    >
      <Icon name="filters" />
      <span>{t("directory.filters")}</span>
    </button>
  );
  const controls = (
    <div className={c.body} data-duel-settings={paired ? "" : undefined}>
      <div className={c.cards}>
        {entries.map((entry, i) => (
          <PlayerCard
            key={comparisonKey(kept[i])}
            entry={resource.value?.[i] || entry}
            replaces={entry.replaces}
            index={i}
            settingsOnly={paired}
            sample={resource.value?.[i]}
            seasons={f.manifest.seasons.map((s) => s.id)}
            competitions={competitionsOf(i, entry)}
            onChange={(patch) => change(i, patch)}
            onRemove={
              ids
                ? paired
                  ? null
                  : () => setPreview(entries.filter((_, idx) => i !== idx))
                : () => {
                    r.toggleComparison(kept[i]);
                    if (paired) onClose();
                  }
            }
          />
        ))}
      </div>
      <div className={c.toolbar}>
        <div className="pc-line">
          <span>{t("players.basisAria")}</span>
          <SelectPill
            label={td("player.cmp.valuesAria")}
            value={basis}
            options={BASE_KEYS.map(([value, key]) => ({
              value,
              label: td(key),
            }))}
            onChange={setBasis}
          />
        </div>
        <div className="pc-line">
          <span>{t("research.indicators")}</span>
          <SelectPill
            label={td("player.cmp.presetAria")}
            value={preset}
            display={!preset ? td("player.cmp.axesPicker") : null}
            options={Object.entries(METRIC_PRESETS).map(([value, item]) => ({
              value,
              label: localizeMetricPreset(value, t, item.label),
            }))}
            onChange={(id) => setKeys(METRIC_PRESETS[id].keys)}
          />
        </div>
        <div className={c.toolbarEnd}>
          <button
            type="button"
            className={c.pill}
            aria-pressed={withMedian}
            onClick={() => setWithMedian((v) => !v)}
          >
            {td("player.cmp.posMedianBtn")}
          </button>
          <label className={c.minutes}>
            {td("player.cmp.minShort")}
            <input
              type="number"
              aria-label={td("player.cmp.minPeersAria")}
              min="0"
              max="9000"
              step="90"
              value={minMinutes}
              onChange={(e) =>
                setMinMinutes(
                  Math.max(0, Math.min(9000, Number(e.target.value) || 0)),
                )
              }
            />
          </label>
          <MetricPicker
            label={td("player.cmp.axesPicker")}
            value={keys}
            onChange={setKeys}
          />
        </div>
      </div>
    </div>
  );
  const body =
    entries.length < 2 ? (
      <Empty>{td("player.cmp.selectAtLeastTwo")}</Empty>
    ) : (
      <div
        className={paired ? "pc-duel" : c.body}
        data-duel={paired ? "" : undefined}
      >
        <style href="vega-comparison" precedence="profile">
          {duelStyles}
        </style>
        {ids && (
          <div className="pc-top">
            <h1 className="sr-only">{title}</h1>
            <small>{season}</small>
            {options}
          </div>
        )}
        {paired
          ? settings && (
              <Modal
                title={t("directory.filters")}
                className="pc-sheet"
                onClose={() => setSettings(false)}
                footer={
                  <button
                    className="button button-primary"
                    data-duel-apply=""
                    onClick={() => setSettings(false)}
                  >
                    {t("ui.apply")}
                  </button>
                }
              >
                {controls}
              </Modal>
            )
          : controls}
        <AsyncState resource={resource}>
          {(samples) => (
            <ComparisonContent
              samples={samples}
              reference={kept.findIndex((entry) => entry.replaces)}
              basis={basis}
              duel={
                paired
                  ? {
                      gameLogs,
                      quickScope: canSwitch && {
                        label: scopeName(baseEntries[0], 0),
                        domestic: !!leagues,
                        switchTo: (league) =>
                          setLeagues(league ? domesticIds : null),
                      },
                      setBasis,
                      preset,
                      setPreset: (id) => setKeys(METRIC_PRESETS[id].keys),
                      scope: [...new Set(entries.map(scopeName))].join(" / "),
                    }
                  : null
              }
              keys={
                paired && preset === "overview"
                  ? openKeys(OVERVIEW_STATS, everyFigure)
                  : keys
              }
              withMedian={withMedian}
              minMinutes={minMinutes}
              active={active}
              onActive={setActive}
            />
          )}
        </AsyncState>
      </div>
    );
  if (ids) return body;
  return (
    <Modal
      title={title}
      onClose={onClose}
      className={`research-wide-dialog pc-dialog ${c.dialog}`}
      header={
        paired ? (
          <>
            <h2>{title}</h2>
            {options}
          </>
        ) : null
      }
    >
      {body}
    </Modal>
  );
}
