"use client";
import React, { useState } from "react";
import { Empty, Media, Pager } from "./UI.jsx";
import { clubLabel } from "./HomeCommon.jsx";
import {
  RacePlayer,
  RoundPitch,
  RoundSelect,
  RoundSkeleton,
  SeasonGrade,
} from "./LeagueRoundCards.jsx";
import { number } from "../services/format.js";
import {
  racePage,
  roundLabel,
  useLeagueRace,
  useLeagueRounds,
} from "../services/league-rounds.js";
import { useI18n } from "../i18n/I18nProvider.jsx";
import { localizeRoundLabel } from "../i18n/details-client.js";

/**
 * A league's « Joueurs » view (VI-44): the whole Player of the Season race after a closed
 * round, by the card's rule and with its grade, 20 a page.
 */
export default function LeagueRace({
  competition,
  season,
  leagueLayout = false,
}) {
  const { t, td, locale } = useI18n();
  const rounds = useLeagueRounds(competition, season);
  const [picked, setPicked] = useState("");
  const [page, setPage] = useState(1);
  const key = picked || rounds.value?.latest || "";
  const race = useLeagueRace(key ? competition : null, season, key);
  const closed = (rounds.value?.rounds || [])
    .filter((r) => r.status !== "open")
    .reverse();
  const body = race.value;
  const shown = racePage(body?.race, page);
  const loading = rounds.loading || race.loading;
  const roundName = body
    ? localizeRoundLabel(roundLabel(body.round), td, locale)
    : "";
  const told = leagueLayout && !race.error ? body : null;
  const team = told?.team;
  const count = number(body?.raceTotal ?? body?.race?.length ?? 0);
  const note = td("comp.race.rankedNote", { count });
  const ranking = (
    <div className="league-race-view">
      <div className="league-race-view-head">
        <div className="league-race-title">
          <h3 className="league-race-heading">
            {!leagueLayout && body
              ? td("comp.race.afterRound", { round: roundName })
              : td("comp.round.porsTitle")}
          </h3>
          <p className="card-note" title={leagueLayout ? note : undefined}>
            {body
              ? leagueLayout
                ? t("ranking.playersCount", { count, roleSuffix: "" })
                : note
              : "\u00a0"}
          </p>
        </div>
        <RoundSelect
          closed={closed}
          value={key}
          onChange={(next) => {
            setPicked(next);
            setPage(1);
          }}
        />
      </div>
      {loading && !body ? (
        <RoundSkeleton rows={6} width={80} step={8} />
      ) : race.error ? (
        <div className="notice" role="alert">
          {td("comp.race.unavailable")}{" "}
          <button className="button button-secondary" onClick={race.retry}>
            {t("errors.retry")}
          </button>
        </div>
      ) : !body?.race?.length ? (
        <Empty>{td("comp.round.notEnoughMatches")}</Empty>
      ) : (
        <>
          <div
            className="table-scroll"
            role="region"
            aria-label={td("comp.race.tableAria")}
            tabIndex={0}
          >
            <table
              className="data-table league-race-table"
              aria-label={td("comp.race.tableAria")}
            >
              <thead>
                <tr>
                  <th scope="col">#</th>
                  <th scope="col">{t("home.colPlayer")}</th>
                  {leagueLayout && (
                    <>
                      <th scope="col" className="ls-player-club">
                        {t("home.club")}
                      </th>
                      <th scope="col" title={t("home.matchesPlayed")}>
                        {t("competitions.colPlayed")}
                      </th>
                    </>
                  )}
                  <th scope="col" className="league-race-minutes">
                    {t("report.minutes")}
                  </th>
                  <th scope="col">{t("report.gradeCol")}</th>
                </tr>
              </thead>
              <tbody>
                {shown.rows.map((p) => (
                  <tr key={p.playerId}>
                    <td className="league-race-rank">{p.rank}</td>
                    <th scope="row">
                      <RacePlayer player={p} compact={leagueLayout} />
                    </th>
                    {leagueLayout && (
                      <>
                        <td className="ls-player-club">
                          <span title={p.team}>
                            <Media name={p.team} url={p.teamImageUrl} />
                            <span>{clubLabel(p.team)}</span>
                          </span>
                        </td>
                        <td>{number(p.matches)}</td>
                      </>
                    )}
                    <td className="league-race-minutes">{number(p.minutes)}</td>
                    <td>
                      <SeasonGrade value={p.grade} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pager
            page={shown.page}
            total={shown.pages}
            onChange={setPage}
            label={td("comp.race.pagesAria")}
          />
        </>
      )}
    </div>
  );
  // A round without a team says so in the team's place; where nobody is graded, the ranking's own sentence is enough.
  if (!team && !told?.race?.length) return ranking;
  return (
    <div className="ls-players">
      {ranking}
      <section className="ls-week">
        <div className="ls-heading">
          <h2>{td("comp.round.totrTitle")}</h2>
          <span
            title={
              team && td("comp.round.totrNote", { formation: team.formation })
            }
          >
            {roundName}
            {team && ` · ${team.formation}`}
          </span>
        </div>
        {team ? (
          <RoundPitch team={team} roundName={roundName} />
        ) : (
          <p className="standings-note">{td("comp.round.totrEmpty")}</p>
        )}
      </section>
    </div>
  );
}
