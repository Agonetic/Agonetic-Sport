"use client";
import React from "react";
import { useI18n } from "../i18n/I18nProvider.jsx";
import { pluralKey } from "../i18n/engine.js";
import { GRADE_HIGH, matchGrade10 } from "../services/grades.js";
import { number } from "../services/format.js";

export const countLabel = (t, base, n) =>
  t(pluralKey(base, n), { count: number(n) });
/** Goals and assists as words, only those there are: « 1 but · 2 passes », « » for none. */
export const tally = (t, goals, assists) =>
  [
    goals > 0 && countLabel(t, "common.goal", goals),
    assists > 0 && countLabel(t, "common.assist", assists),
  ].filter(Boolean);
/** A 69.6 rounds to GRADE_HIGH (70) and displays as a filled 7.0 (FAILURE_MODES § 80). */
export function GradePill({ grade }) {
  const { t } = useI18n();
  const known = Number.isFinite(grade);
  const shown = known ? number(matchGrade10(grade), 1) : null;
  return (
    <span
      className="home-grade"
      data-high={known && Math.round(grade) >= GRADE_HIGH ? "" : undefined}
      aria-label={
        known
          ? t("home.gradeAria", { grade: shown })
          : t("home.noGradeThisWeek")
      }
    >
      {known ? shown : "–"}
    </span>
  );
}
