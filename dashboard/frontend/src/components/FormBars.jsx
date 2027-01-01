"use client";
import Link from "next/link";
import React, { useEffect, useRef, useState } from "react";
import { useFootballData } from "../hooks/FootballContext.jsx";
import { Media } from "./UI.jsx";
import { matchGrade10 } from "../services/grades.js";
import s from "./FormBars.module.css";
import { useI18n } from "../i18n/I18nProvider.jsx";
import {
  formatLocalizedDate,
  formatLocalizedNumber,
  localizeResultWord,
} from "../i18n/details-client.js";

/* A player's recent form: one column per rated match, the one being read in the club's colour (the
   last by default) and the others grey, the period's average as a dotted hairline, and under each the
   match it stands for. Each column links to its match; hover or focus opens a short tip, a first
   tap on a touch screen opens the match's line under the chart instead. */

const resultLower = (code, t) =>
  code === "V"
    ? t("common.win")
    : code === "N"
      ? t("common.draw")
      : code === "D"
        ? t("common.loss")
        : code;

const day = (value, narrow, locale) => {
  if (!value) return "";
  return formatLocalizedDate(
    String(value).slice(0, 10),
    locale,
    narrow
      ? { day: "2-digit", month: "2-digit", timeZone: "UTC" }
      : { day: "numeric", month: "short", timeZone: "UTC" },
  );
};
const versus = (item, td) => (item.home ? "vs" : td("chart.form.at"));
const scoreText = (item) =>
  item.score ? `${item.score.for}–${item.score.against}` : "";
const formatGrade10 = (grade, locale) =>
  formatLocalizedNumber(matchGrade10(grade), 1, locale);
/** What a screen reader hears for a column: who, how it ended, when, the grade. */
function describe(item, t, td, locale) {
  const parts = [
    item.opponent
      ? `${versus(item, td)} ${item.opponent.name}`
      : item.competition || td("chart.form.match"),
  ];
  if (item.result && item.score)
    parts.push(`${resultLower(item.result, t)} ${scoreText(item)}`);
  if (item.date) parts.push(day(item.date, false, locale));
  parts.push(
    td("chart.form.gradeNum", { grade: formatGrade10(item.grade, locale) }),
  );
  return parts.join(", ");
}

/** The drawing follows its box's real width, so text and marks keep their pixel size. */
function useWidth(fallback) {
  const ref = useRef(null);
  const [width, setWidth] = useState(fallback);
  useEffect(() => {
    const node = ref.current;
    if (!node || typeof ResizeObserver === "undefined") return undefined;
    const update = () => node.clientWidth && setWidth(node.clientWidth);
    update();
    const observer = new ResizeObserver(update);
    observer.observe(node);
    return () => observer.disconnect();
  }, []);
  return [ref, width];
}

/** A column: straight at zero, rounded at the grade's end. */
const columnPath = (x, top, width, foot) =>
  `M${x} ${foot}V${top + 3}q0-3 3-3h${width - 6}q3 0 3 3V${foot}z`;

export default function FormBars({ items, average, ariaLabel }) {
  const f = useFootballData();
  const { t, td, locale } = useI18n();
  const [ref, width] = useWidth(1000);
  const [active, setActive] = useState(null);
  const [tapped, setTapped] = useState(false);
  const touch = useRef(false);
  const narrow = width < 560;
  const n = items.length;
  const height = narrow ? 132 : 150;
  const top = 24;
  const inner = height - top - 2;
  const gutter = narrow ? 28 : 36; // the average's figure
  const plot = Math.max(1, width - gutter);
  const column = plot / Math.max(1, n);
  const bar = Math.min(18, column * 0.5);
  const lit = active ?? n - 1;
  const x = (i) => column * (i + 0.5);
  const y = (value) =>
    top + inner - (Math.max(0, Math.min(100, value)) / 100) * inner;
  const mean = Number.isFinite(average) ? average : null;
  const meanLabel = mean != null ? formatGrade10(mean, locale) : null;
  const tip = active != null && !tapped ? items[active] : null;
  const picked = active != null && tapped ? items[active] : null;
  const href = (item) => f.href("/matchs/", { id: item.matchId });

  return (
    <div
      className={s.root}
      ref={ref}
      data-narrow={narrow ? "" : undefined}
      data-tight={column < 46 ? "" : undefined}
    >
      <svg
        className={s.plot}
        width="100%"
        height={height}
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label={ariaLabel}
      >
        {active != null && (
          <rect
            className={s.band}
            x={x(active) - column / 2 + 4}
            y={0}
            width={Math.max(0, column - 8)}
            height={height}
          />
        )}
        <line
          className={s.base}
          x1={0}
          x2={plot}
          y1={y(0) + 0.5}
          y2={y(0) + 0.5}
        />
        {mean != null && (
          <g data-average={meanLabel}>
            <line
              className={s.average}
              x1={0}
              x2={plot + 4}
              y1={y(mean)}
              y2={y(mean)}
            />
            <text
              className={s.averageText}
              x={width}
              y={y(mean) + 4}
              textAnchor="end"
            >
              {meanLabel}
            </text>
          </g>
        )}
        {items.map((item, i) => (
          <path
            key={item.key}
            data-bar={formatGrade10(item.grade, locale)}
            fill={i === lit ? "var(--club)" : "var(--chart-rest)"}
            d={columnPath(
              x(i) - bar / 2,
              Math.min(y(item.grade), y(0) - 3),
              bar,
              y(0),
            )}
          />
        ))}
        {items.map((item, i) => (
          <g key={item.key}>
            <text
              className={`${s.value} ${i === lit ? "" : s.dim}`}
              x={x(i)}
              y={y(item.grade) - 10}
              textAnchor="middle"
            >
              {formatGrade10(item.grade, locale)}
            </text>
          </g>
        ))}
      </svg>
      <ol
        className={s.columns}
        style={{
          width: `${(plot / width) * 100}%`,
          gridTemplateColumns: `repeat(${Math.max(1, n)}, minmax(0, 1fr))`,
          marginTop: -height,
        }}
      >
        {items.map((item, i) => (
          <li key={item.key}>
            <Link
              href={href(item)}
              prefetch={false}
              className={s.column}
              style={{ paddingTop: height + 10 }}
              data-active={active === i ? "" : undefined}
              aria-label={describe(item, t, td, locale)}
              onPointerDown={(event) => {
                touch.current = event.pointerType === "touch";
              }}
              onPointerEnter={(event) => {
                if (event.pointerType === "touch") return;
                setTapped(false);
                setActive(i);
              }}
              onPointerLeave={(event) => {
                if (event.pointerType === "touch" || tapped) return;
                setActive(null);
              }}
              onFocus={() => {
                if (touch.current) return;
                setTapped(false);
                setActive(i);
              }}
              onBlur={() => !tapped && setActive(null)}
              onClick={(event) => {
                // A first tap shows the match under the chart; a second one opens it.
                if (touch.current && !(tapped && active === i)) {
                  event.preventDefault();
                  setTapped(true);
                  setActive(i);
                }
              }}
            >
              {item.opponent ? (
                <>
                  <span className={s.crest} aria-hidden="true">
                    <Media
                      name={item.opponent.name}
                      url={item.opponent.imageUrl}
                    />
                  </span>
                  <span className={s.name}>
                    <span>{versus(item, td)}</span> {item.opponent.name}
                  </span>
                </>
              ) : (
                <>
                  <span className={s.crest} aria-hidden="true" />
                  <span className={s.name}>{item.competition}</span>
                </>
              )}
              {item.score && (
                <span className={s.score}>
                  <i data-result={item.result} />
                  {scoreText(item)}
                </span>
              )}
              <span className={s.date}>{day(item.date, narrow, locale)}</span>
            </Link>
          </li>
        ))}
      </ol>
      {tip && (
        <div
          className={s.tip}
          style={
            active < n / 2
              ? { left: column * (active + 1) + 4 }
              : { right: width - column * active + 4 }
          }
          role="presentation"
        >
          <strong>
            {tip.opponent && (
              <Media name={tip.opponent.name} url={tip.opponent.imageUrl} />
            )}
            {tip.opponent
              ? `${versus(tip, td)} ${tip.opponent.name}`
              : tip.competition}
          </strong>
          <span>
            {[
              tip.opponent && tip.competition,
              Number.isFinite(tip.minutes) && `${tip.minutes}′`,
            ]
              .filter(Boolean)
              .join(" · ")}
          </span>
          <span>
            {td("chart.form.goalsAssists")} <b>{tip.goalsAssists}</b>
          </span>
          <em>{td("chart.form.viewMatch")}</em>
        </div>
      )}
      {picked && (
        <div className={s.detail}>
          {picked.opponent && (
            <Media name={picked.opponent.name} url={picked.opponent.imageUrl} />
          )}
          <div>
            <strong>
              {picked.opponent
                ? `${versus(picked, td)} ${picked.opponent.name}`
                : picked.competition}
            </strong>
            <span>
              {[
                picked.result &&
                  picked.score &&
                  `${localizeResultWord(picked.result, t)} ${scoreText(picked)}`,
                day(picked.date, false, locale),
                Number.isFinite(picked.minutes) && `${picked.minutes}′`,
                `${td("chart.form.gaShort")}\u00a0${String(picked.goalsAssists).replaceAll(" ", "\u00a0")}`,
              ]
                .filter(Boolean)
                .join(" · ")}
            </span>
          </div>
          <Link href={href(picked)} prefetch={false}>
            {td("chart.form.match")} →
          </Link>
        </div>
      )}
    </div>
  );
}
