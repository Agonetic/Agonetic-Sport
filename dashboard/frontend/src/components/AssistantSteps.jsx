"use client";
// What the assistant reads before it answers, as it does it: each read, then what it found, every name with its page.
// Once the answer is there it is one line above it, opened by a click (services/assistant-steps.js).
import { useState } from "react";
import Link from "next/link";
import { useI18n } from "../i18n/I18nProvider.jsx";
import { isUnderWay, lineOf, wordsOf } from "../services/assistant-steps.js";
import DotLoader from "./DotLoader.jsx";
import s from "./AssistantSteps.module.css";

const Page = ({ page, name }) => (
  <Link prefetch={false} href={page}>
    {name}
  </Link>
);

/** `isWaiting`: nothing of the answer is there yet. `seconds`: how long that lasted, when this tab saw it. */
export default function AssistantSteps({
  steps,
  copy,
  isRunning,
  isWaiting,
  seconds,
}) {
  const { t, locale } = useI18n();
  const [isOpen, setIsOpen] = useState(false);
  if (!steps.length && !isWaiting) return null;
  const nameOf = (key) => copy.chart.measures[key] ?? t(`metrics.${key}`);
  const list = (
    <ol className={s.steps}>
      {steps.map((step, index) => {
        const words = wordsOf(step, copy, nameOf);
        return (
          <li key={index}>
            {isRunning && isUnderWay(step) ? (
              <DotLoader />
            ) : (
              <svg viewBox="0 0 16 16" aria-hidden="true">
                <path d={step.ok === false ? "M4 8h8" : "m3.5 8.4 3 3 6-6.6"} />
              </svg>
            )}
            <div>
              <strong>{words.label}</strong>
              {words.subject && ", "}
              {words.page ? (
                <Page page={words.page} name={words.subject} />
              ) : (
                words.subject
              )}
              {words.measure && ` · ${words.measure}`}
              {step.ok === false && <p>{copy.nothing}</p>}
              {words.others.length > 0 && (
                <p>
                  {words.others.map((one, place) => (
                    <span key={one.page}>
                      {place > 0 && ", "}
                      <Page {...one} />
                    </span>
                  ))}
                </p>
              )}
            </div>
          </li>
        );
      })}
      {isWaiting && !steps.some(isUnderWay) && (
        <li>
          <DotLoader />
          <div>{copy.thinking}</div>
        </li>
      )}
    </ol>
  );
  if (isWaiting) return list;
  const line = lineOf(steps, copy);
  if (seconds)
    line.push(
      new Intl.NumberFormat(locale, { style: "unit", unit: "second" }).format(
        seconds,
      ),
    );
  return (
    <>
      <button
        type="button"
        className={s.line}
        aria-expanded={isOpen}
        onClick={() => setIsOpen(!isOpen)}
      >
        <span>{line.join(" · ")}</span>
        <svg viewBox="0 0 16 16" aria-hidden="true">
          <path d="m4.5 6.3 3.5 3.5 3.5-3.5" />
        </svg>
      </button>
      {isOpen && list}
    </>
  );
}
