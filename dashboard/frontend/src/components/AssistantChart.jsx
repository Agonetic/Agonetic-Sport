"use client";
// The chart of an answer: the lines of a read as bars, from the read itself (services/assistant-chart.js), never from
// the model's words. A reader changes the measure and raises the minutes; a line under the mouse, the finger or the
// keyboard's focus says the rest of its figures, which a screen reader finds on every line.
import { memo, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { pluralKey, translate } from "../i18n/engine.js";
import { useI18n } from "../i18n/I18nProvider.jsx";
import {
  ROWS_SHOWN,
  digitsOf,
  linesOf,
  measuresOf,
  minutesOf,
} from "../services/assistant-chart.js";
import s from "./AssistantChart.module.css";

const BASES = {
  total: "players.basisTotal",
  perMatch: "players.basisPerMatch",
  per90: "directory.per90",
};

export default memo(function AssistantChart({ chart, copy }) {
  const { t, lang, locale } = useI18n();
  const { rows, scope } = chart;
  const measures = useMemo(() => measuresOf(chart), [chart]);
  const range = useMemo(() => minutesOf(chart), [chart]);
  const [chosen, setChosen] = useState(0);
  const [minutes, setMinutes] = useState(range?.min ?? 0);
  const [shown, setShown] = useState(ROWS_SHOWN);
  // The line whose figures are open, by its place among `rows`.
  const [open, setOpen] = useState(null);
  const list = useRef(null);
  useEffect(() => {
    if (open === null) return undefined;
    // A finger has no way out of a line: a touch elsewhere closes it.
    const leave = (event) =>
      !list.current?.contains(event.target) && setOpen(null);
    document.addEventListener("pointerdown", leave);
    return () => document.removeEventListener("pointerdown", leave);
  }, [open]);

  const whole = new Intl.NumberFormat(locale);
  const say = (key, values) => translate(copy, key, values, lang);
  const measure = measures[chosen];
  const ranked = measures.filter((one) => one.isRanked);
  const isOneStat = measures.every((one) => one.key === measures[0].key);
  const labelOf = ({ key }) => copy.measures[key] ?? t(`metrics.${key}`);
  const baseOf = ({ base }) => t(BASES[base]);
  const text = (one, value) => {
    const digits = digitsOf(rows, one);
    const isShare = one.unit === "percent";
    return new Intl.NumberFormat(locale, {
      style: isShare ? "percent" : "decimal",
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
    }).format(isShare ? value / 100 : value);
  };
  const day = (date) =>
    new Intl.DateTimeFormat(locale, {
      dateStyle: "long",
      timeZone: "UTC",
    }).format(new Date(date));
  /** The figures of a line that its bar does not say. */
  const othersOf = (row) =>
    [
      row.matches != null &&
        t(pluralKey("common.match", row.matches), { count: row.matches }),
      row.minutes != null &&
        say("played", { count: whole.format(row.minutes) }),
      ...measures
        .filter((one) => one !== measure)
        .map(
          (one) =>
            `${isOneStat ? baseOf(one) : labelOf(one)} : ${text(one, one.valueOf(row))}`,
        ),
    ].filter(Boolean);

  const lines = linesOf(rows, measure, minutes);
  const highest = lines[0]?.value || 1;
  const title = isOneStat
    ? [
        labelOf(measure),
        ranked.length < 2 &&
          measure.base &&
          measure.base !== "total" &&
          baseOf(measure),
      ]
    : [scope[0]];
  const under = [
    ...(isOneStat ? scope : scope.slice(1)),
    chart.round && copy.rounds[chart.round],
    chart.from && say("since", { date: day(chart.from) }),
    chart.to && say("until", { date: day(chart.to) }),
  ];
  const joined = (parts) => parts.filter(Boolean).join(" · ");

  return (
    <figure className={s.chart} aria-label={joined([...title, ...under])}>
      <figcaption>
        <strong>{joined(title)}</strong> {joined(under)}
      </figcaption>
      {(ranked.length > 1 || range) && (
        <div className={s.controls}>
          {ranked.length > 1 && (
            <div className={s.measures}>
              {measures.map(
                (one, index) =>
                  one.isRanked && (
                    <button
                      key={index}
                      type="button"
                      aria-pressed={index === chosen}
                      onClick={() => setChosen(index)}
                    >
                      {isOneStat ? baseOf(one) : labelOf(one)}
                    </button>
                  ),
              )}
            </div>
          )}
          {range && (
            <label>
              <input
                type="range"
                {...range}
                value={minutes}
                style={{
                  "--at": `${((minutes - range.min) / (range.max - range.min)) * 100}%`,
                }}
                onChange={(event) => {
                  setMinutes(+event.target.value);
                  setOpen(null);
                }}
              />
              <span>{say("minutes", { count: whole.format(minutes) })}</span>
            </label>
          )}
        </div>
      )}
      <ol ref={list} data-open={open !== null || undefined}>
        {lines.slice(0, shown).map(({ row, value }) => {
          const id = rows.indexOf(row);
          const others = othersOf(row);
          return (
            <li
              key={id}
              data-on={id === open || undefined}
              onPointerEnter={(event) =>
                event.pointerType === "mouse" && setOpen(id)
              }
              onPointerLeave={(event) =>
                event.pointerType === "mouse" && setOpen(null)
              }
              onClick={(event) =>
                event.nativeEvent.pointerType !== "mouse" &&
                event.detail > 0 &&
                setOpen(id === open ? null : id)
              }
              onFocus={(event) =>
                event.target.matches(":focus-visible") && setOpen(id)
              }
              onBlur={() => setOpen(null)}
            >
              <span className={s.name}>
                {row.page ? (
                  <Link prefetch={false} href={row.page}>
                    {row.name}
                  </Link>
                ) : (
                  row.name
                )}
                {row.team && <small>{row.team}</small>}
              </span>
              <span className={s.bar} style={{ "--share": value / highest }}>
                <b>{text(measure, value)}</b>
              </span>
              {others.length > 0 && (
                <span className="sr-only">{others.join(", ")}</span>
              )}
              {id === open && others.length > 0 && (
                <span role="tooltip" aria-hidden="true">
                  {others.join(" · ")}
                </span>
              )}
            </li>
          );
        })}
      </ol>
      {lines.length > shown && (
        <button
          type="button"
          className={s.more}
          onClick={() => setShown(shown + ROWS_SHOWN)}
        >
          {copy.more}
        </button>
      )}
    </figure>
  );
});
