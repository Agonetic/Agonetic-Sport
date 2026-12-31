"use client";
// Players side by side in an answer: each criterion with its figure, and under it a bar for the place among the players
// of the same position, from the read itself (backend/assistant/src/tools/recruiter.mjs). In the read's own order. Or a
// club beside its season before and its championship's average, its place being among the clubs (investigation.mjs).
import { memo, useRef, useState } from "react";
import Link from "next/link";
import { translate } from "../i18n/engine.js";
import { useI18n } from "../i18n/I18nProvider.jsx";
import { digitsOf, bestOf } from "../services/assistant-chart.js";
import chartStyles from "./AssistantChart.module.css";
import s from "./AssistantComparison.module.css";

export default memo(function AssistantComparison({ chart, copy }) {
  const { t, lang, locale } = useI18n();
  const [isSharing, setIsSharing] = useState(false);
  const figure = useRef(null);
  const { rows, scope, measures, position } = chart;
  const isClub = chart.kind === "club";
  const said = isClub ? copy.comparison.clubs : copy.comparison;
  // Of a club's figures the highest is not always the best, and nobody is to be chosen.
  const highest = isClub ? [] : bestOf(chart);
  const format = (value, options) =>
    new Intl.NumberFormat(locale, options).format(value);
  // « Buts attendus · xG »: the head of a column has room for the short one.
  const labels = measures.map(({ key }) =>
    (copy.measures[key] ?? t(`metrics.${key}`)).split(" · ").at(-1),
  );
  const text = (index, value) => {
    if (value == null) return "–";
    const isShare = measures[index].unit === "percent";
    const valueOf = (row) => row.values[index];
    const isLarge = rows.some((row) => valueOf(row) >= 10);
    const digits = isShare
      ? 0
      : digitsOf(rows, { base: isLarge ? "total" : "per90", valueOf });
    return format(isShare ? value / 100 : value, {
      style: isShare ? "percent" : "decimal",
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
    });
  };
  const joined = (parts) => parts.filter(Boolean).join(" · ");
  const title = isClub
    ? labels[0]
    : position
      ? t(`ranking.role.${position}`)
      : copy.comparison.title;
  const under = joined([
    chart.isEurope && t("home.top7Europe"),
    ...scope,
    chart.minutes &&
      translate(copy, "minutes", { count: format(chart.minutes) }, lang),
  ]);
  const nameOf = (row) => (row.isAverage ? said.average : row.name);
  const aboutOf = (row) =>
    joined([
      row.isAverage && row.name,
      row.team,
      row.age != null &&
        format(row.age, { style: "unit", unit: "year", unitDisplay: "long" }),
      row.isReference && copy.comparison.reference,
    ]);
  const cellsOf = (row) =>
    measures.map((_, index) => ({
      text: text(index, row.values[index]),
      place: row.ranks[index] == null ? null : row.ranks[index] / 100,
      isHighest:
        row.values[index] != null && row.values[index] === highest[index],
    }));

  /** What is on the screen, as a picture. */
  async function share() {
    setIsSharing(true);
    try {
      const { shareChart } = await import("../services/chart-image.js");
      await shareChart(
        {
          title,
          under,
          heads: labels,
          lines: rows.map((row) => ({
            name: nameOf(row),
            team: aboutOf(row),
            cells: cellsOf(row),
          })),
        },
        figure.current,
      );
    } finally {
      setIsSharing(false);
    }
  }

  return (
    <figure
      ref={figure}
      className={chartStyles.chart}
      aria-label={joined([title, under])}
    >
      <figcaption>
        <strong>{title}</strong> {under}
      </figcaption>
      <button
        type="button"
        className={chartStyles.share}
        aria-label={copy.share}
        title={copy.share}
        disabled={isSharing}
        onClick={share}
      >
        <svg viewBox="0 0 20 20" aria-hidden="true">
          <path d="M10 12.5V2.8M6.6 6 10 2.6 13.4 6M4 10v6.2h12V10" />
        </svg>
      </button>
      {/* Its parts are named: a phone lays them out as blocks, which would take their meaning from the tags. */}
      <table
        role="table"
        className={s.table}
        data-pairs={[1, 2, 4].includes(measures.length) || undefined}
      >
        <thead role="rowgroup">
          <tr role="row">
            <td role="cell" />
            {labels.map((label, index) => (
              <th key={index} role="columnheader" scope="col">
                {label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody role="rowgroup">
          {rows.map((row, line) => (
            <tr key={line} role="row" data-reference={row.isReference}>
              <th role="rowheader" scope="row">
                {row.page ? (
                  <Link prefetch={false} href={row.page}>
                    {nameOf(row)}
                  </Link>
                ) : (
                  nameOf(row)
                )}
                <small>{aboutOf(row)}</small>
              </th>
              {cellsOf(row).map((cell, index) => (
                <td
                  key={index}
                  role="cell"
                  data-label={labels[index]}
                  data-highest={cell.isHighest || undefined}
                >
                  <b>{cell.text}</b>
                  {cell.place != null && (
                    <>
                      <i style={{ "--place": cell.place }} />
                      <span>
                        {translate(
                          said,
                          "better",
                          { share: format(cell.place, { style: "percent" }) },
                          lang,
                        )}
                      </span>
                    </>
                  )}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      <p className={s.note}>
        {translate(said, "note", { count: chart.clubs }, lang)}
      </p>
    </figure>
  );
});
