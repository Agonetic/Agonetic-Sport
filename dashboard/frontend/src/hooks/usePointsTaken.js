"use client";
import { useMemo } from "react";
import { deductionsOf } from "../services/points-deducted.js";
import { useResourceBootstrap } from "../services/resource-bootstrap.js";
import { json, useResource } from "../services/resources.js";

const NONE = new Map();

/**
 * The points a league took from its clubs this season, by club: brought by the page (server/home-bootstrap.js), else
 * read on the league's table. Undefined while that table is being read; none without a league, or if the table does not
 * answer or says none. A league without an official table has none to say: the home's server brings that answer, and the
 * schedule does not ask (OFFICIAL_LEAGUES, services/official-leagues.js).
 */
export function usePointsTaken(leagueId, season) {
  const brought = useResourceBootstrap()?.pointsTaken?.[season]?.[leagueId];
  const asked = Boolean(season && leagueId && !brought);
  const path = `/api/standings?${new URLSearchParams({ competition: leagueId || "", season: season || "" })}`;
  const table = useResource(
    `points-taken:${path}`,
    () =>
      json(path).catch((error) =>
        error.status === 404 ? null : Promise.reject(error),
      ),
    asked,
  );
  return useMemo(
    () =>
      brought
        ? new Map(Object.entries(brought))
        : table.value
          ? deductionsOf(table.value)
          : asked && table.loading
            ? undefined
            : NONE,
    [brought, asked, table.value, table.loading],
  );
}
