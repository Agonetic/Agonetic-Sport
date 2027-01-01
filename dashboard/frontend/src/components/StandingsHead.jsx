"use client";
import React from "react";
import { useI18n } from "../i18n/I18nProvider.jsx";
import { Term } from "./Hint.jsx";

const points = ["Pts", "competitions.colPts"];
const record = [
  ["J", "competitions.colPlayed"],
  ["G", "competitions.colWon"],
  ["N", "competitions.colDrawn"],
  ["D", "competitions.colLost"],
  ["BP", "competitions.colGF"],
  ["BC", "competitions.colGA"],
  ["Diff.", "competitions.colGD"],
];

export function StandingsHead({ team, pointsLast = false }) {
  const { t } = useI18n();
  const columns = pointsLast ? [...record, points] : [points, ...record];
  return (
    <thead>
      <tr>
        <th scope="col">#</th>
        <th scope="col">
          <Term label="Équipe">{team}</Term>
        </th>
        {columns.map(([label, key]) => (
          <th scope="col" key={key}>
            <Term label={label}>{t(key)}</Term>
          </th>
        ))}
      </tr>
    </thead>
  );
}
