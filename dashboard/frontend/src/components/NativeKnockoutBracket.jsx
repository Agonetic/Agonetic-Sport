"use client";
import React, { useEffect, useMemo, useState } from "react";
import { AsyncState } from "./UI.jsx";
import KnockoutBracket from "./KnockoutBracket.jsx";
import { useFootballData } from "../hooks/FootballContext.jsx";
import { json, useResource } from "../services/resources.js";
import { compactGeneration } from "../services/compact-reads.js";
import { standingsOfSeason } from "../services/competition-standings.js";
import { cupWorkerSnapshot } from "../services/cup-worker-client.js";
import { WORLD_CUP_ID } from "../services/cup-catalog.js";
import { normalizeOpenCup } from "../services/cup-matches.js";
import {
  attachNativeMatches,
  domesticPlayoffBrackets,
  nativeKnockoutMatches,
  nativeSingleKnockoutMatches,
} from "../services/knockout-bracket.js";
import { FEATURED_EUROPE_IDS } from "../services/competition-selector.js";
import { sameNationalTeam } from "../services/national-flags.js";
import { useI18n } from "../i18n/I18nProvider.jsx";

function localizeBracketLabel(label, t) {
  const low = String(label || "")
    .trim()
    .toLowerCase();
  if (low === "apertura") return t("competitions.phase.apertura");
  if (low === "clausura") return t("competitions.phase.clausura");
  if (low === "play-offs" || low === "playoffs")
    return t("competitions.phase.playoffs");
  if (low === "barrage" || low === "play-out" || low === "playout")
    return t("competitions.phase.playout");
  return label;
}

export default function NativeKnockoutBracket({
  competition,
  season,
  matches,
  rounds,
  standings = null,
  highlight = "",
  trophy = null,
  domesticPlayoff = false,
}) {
  const f = useFootballData();
  const { t } = useI18n();
  const worldCup = competition.id === WORLD_CUP_ID;
  const [activeBracketId, setActiveBracketId] = useState(null);
  useEffect(() => setActiveBracketId(null), [competition.id, season]);

  const publication = compactGeneration(f.manifest);
  const supplied = rounds && Object.keys(rounds).length > 0;
  const labelled = (match) => String(match.round_name ?? "").trim();
  const inline = matches.some(labelled);
  const needRounds =
    !worldCup && !supplied && (!inline || !matches.every(labelled));
  const needTable = domesticPlayoff && !standings;
  const enabled = worldCup || needRounds || needTable;
  // Only cache remote answers. A new fixture list or table can arrive under the same key.
  const read = useResource(
    `knockout:${competition.id}:${season}:${publication}:${domesticPlayoff}:${needRounds}:${needTable}`,
    async ({ signal } = {}) => {
      if (worldCup) {
        const data = await cupWorkerSnapshot(
          "open-cups",
          "world-cup-history",
          season,
          "/api/open-cups?competition=world-cup-history&season=" +
            encodeURIComponent(season),
          { signal },
        );
        return { matches: normalizeOpenCup(data.matches) };
      }
      const query =
        "?" + new URLSearchParams({ competition: competition.id, season });
      const [days, table] = await Promise.all([
        needRounds
          ? json("/api/matchdays" + query, { signal }).catch((error) => {
              if (!domesticPlayoff) throw error;
              return null;
            })
          : null,
        needTable
          ? json("/api/standings" + query, { signal }).catch(() => null)
          : null,
      ]);
      return {
        rounds: days?.matches,
        standings: standingsOfSeason(table, season),
      };
    },
    enabled,
  );
  const fallback = !enabled || (read.error && (supplied || inline));
  const resource = fallback ? { value: null } : read;
  const fetched = resource.value?.rounds;
  const byMatch = useMemo(() => {
    if (supplied) return rounds;
    if (!fetched || !inline) return fetched;
    // The matchdays lookup fills gaps only. Keep the fixture's own label.
    const extra = { ...fetched };
    for (const match of matches) if (labelled(match)) delete extra[match.id];
    return extra;
  }, [supplied, rounds, fetched, inline, matches]);
  const table = standings || resource.value?.standings;
  const domesticBrackets = useMemo(
    () =>
      domesticPlayoff
        ? domesticPlayoffBrackets(matches, byMatch, {
            standings: table,
            competitionId: competition.id,
          })
        : [],
    [domesticPlayoff, matches, byMatch, table, competition.id],
  );
  const activeDomestic =
    domesticBrackets.find((b) => b.id === activeBracketId) ||
    domesticBrackets[0];
  const bracketMatches = useMemo(() => {
    if (domesticPlayoff) return activeDomestic?.matches || [];
    return worldCup && resource.value?.matches
      ? attachNativeMatches(resource.value.matches, matches, sameNationalTeam)
      : FEATURED_EUROPE_IDS.includes(competition.id)
        ? nativeKnockoutMatches(matches, byMatch)
        : nativeSingleKnockoutMatches(matches, byMatch);
  }, [
    domesticPlayoff,
    activeDomestic,
    worldCup,
    competition.id,
    matches,
    byMatch,
    resource.value,
  ]);

  const hrefForMatch = (id, status) =>
    f.href("/matchs/", {
      tab: status === "scheduled" ? "upcoming" : "results",
      id,
      competition: competition.id,
      sourceSeason: season,
    });

  return (
    <AsyncState resource={resource}>
      {() => (
        <>
          {domesticPlayoff && domesticBrackets.length > 1 && (
            <div
              className="segmented-control"
              role="group"
              aria-label={t("competitions.bracketSeriesAria")}
            >
              {domesticBrackets.map((br) => (
                <button
                  key={br.id}
                  type="button"
                  aria-pressed={br.id === activeDomestic?.id}
                  onClick={() => setActiveBracketId(br.id)}
                >
                  {localizeBracketLabel(br.label, t)}
                </button>
              ))}
            </div>
          )}
          <KnockoutBracket
            key={activeDomestic?.id || "main"}
            matches={bracketMatches}
            hrefForMatch={hrefForMatch}
            nationalTeams={worldCup}
            season={season}
            highlight={highlight}
            trophy={trophy}
          />
        </>
      )}
    </AsyncState>
  );
}
