"use client";
import React from "react";
import { useFootballData } from "../hooks/FootballContext.jsx";
import useVisibleIntent from "../hooks/useVisibleIntent.js";
import { ClubFacts } from "./ClubProfile.jsx";
import ClubRanking from "./ClubRanking.jsx";
import { useI18n } from "../i18n/I18nProvider.jsx";

/**
 * Coach, stadium, foundation and UEFA ranking: external reads, so they only
 * start once the section approaches the viewport. The club's page (§ 86) adds
 * what its identity column held: the squad's figures (`squad`) to the facts,
 * the competitions played (`competitions`, a node) above the UEFA ranking.
 */
export default function ClubInformation({
  dossier,
  squad = [],
  competitions = null,
}) {
  const f = useFootballData();
  const { td } = useI18n();
  const [ref, visible] = useVisibleIntent(`${dossier.id}:${f.season}`);
  return (
    <div className="club-overview-info" ref={ref}>
      {visible && (
        <>
          <ClubFacts
            club={dossier}
            matches={dossier.allRows.map((row) => row.match)}
            more={squad}
          />
          <ClubRanking
            clubId={dossier.id}
            title={competitions ? td("club.info.compsAndEuroRank") : undefined}
            before={competitions}
          />
        </>
      )}
    </div>
  );
}
