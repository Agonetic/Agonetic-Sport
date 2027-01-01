import React, { useEffect, useId, useState } from "react";
import Icon from "./Icon.jsx";
import PlanGate from "./PlanGate.jsx";
import { Segments } from "./UI.jsx";
import SelectPill from "./SelectPill.jsx";
import {
  useFootballData,
  useFootballFilters,
} from "../hooks/FootballContext.jsx";
import {
  CONDITION_METRICS,
  MAX_CONDITIONS,
  POSITIONS,
  RESULTS,
  ROLES,
  VENUES,
  countAdvanced,
  editConditions,
  filterPeriod,
} from "../services/advanced-filters.js";
import { useI18n } from "../i18n/I18nProvider.jsx";
import { localizeMetricLabel, localizePositionBucket } from "../i18n/domain.js";

/** Number input that keeps what is being typed ("7," or "0.") and only
 *  publishes complete numbers. */
function NumberField({ value, onChange, ...props }) {
  const [text, setText] = useState(value == null ? "" : String(value));
  useEffect(() => {
    if (Number.parseFloat(text.replace(",", ".")) !== value)
      setText(value == null ? "" : String(value));
  }, [value]);
  return (
    <input
      type="number"
      inputMode="decimal"
      value={text}
      onBlur={() => {
        if (props.required && !text) setText(String(value));
      }}
      onChange={(e) => {
        setText(e.target.value);
        const parsed = Number.parseFloat(e.target.value.replace(",", "."));
        onChange(Number.isFinite(parsed) ? parsed : null);
      }}
      {...props}
    />
  );
}

export function AdvancedToggle({
  open,
  onToggle,
  controls,
  extraCount = 0,
  shortLabel,
}) {
  const f = useFootballFilters(),
    { t } = useI18n(),
    count = countAdvanced(f.filters.advanced) + extraCount;
  return (
    <button
      type="button"
      className="home-settings-segment advanced-toggle"
      aria-label={t("filters.advanced")}
      aria-expanded={open}
      aria-controls={controls}
      aria-pressed={count > 0}
      onClick={onToggle}
    >
      <Icon name="filters" />
      <span className="advanced-text">{t("filters.advanced")}</span>
      {shortLabel && <span className="pd-short-label">{shortLabel}</span>}
      {count > 0 && <span className="advanced-count">{count}</span>}
    </button>
  );
}

export function AdvancedPanel({ id, children }) {
  const f = useFootballFilters(),
    data = useFootballData(),
    { t } = useI18n(),
    advanced = f.filters.advanced,
    base = useId(),
    scoreFilterReady = Boolean(
      data?.compactMode &&
      data?.manifest?.capabilities?.playerScoreMin === true,
    );
  const groups = [
    ["role", ROLES, t("filters.status"), t("filters.matchStatusAria")],
    ["venue", VENUES, t("filters.venue"), t("filters.matchVenueAria")],
    ["result", RESULTS, t("filters.teamResult")],
  ];
  const update = (change) =>
    f.setFilters((v) => ({
      ...v,
      advanced: { ...v.advanced, ...change(v.advanced) },
    }));
  const used = new Set(advanced.conditions.map((c) => c.key));
  const edit = (index, change) =>
    update(({ conditions }) => ({
      conditions: editConditions(
        conditions,
        advanced.conditions,
        index,
        change,
      ),
    }));
  const add = () =>
    update(({ conditions }) => {
      if (conditions.length >= MAX_CONDITIONS) return null;
      const [key] = CONDITION_METRICS.find(
        ([key]) => !conditions.some((c) => c.key === key),
      );
      return { conditions: [...conditions, { key, min: 1 }] };
    });
  return (
    <div className="advanced-panel" id={id}>
      {children}
      <div className="advanced-field advanced-position-field">
        <span className="advanced-label" id={`${base}-pos`}>
          {t("filters.position")}
        </span>
        <div
          className="segmented-control"
          role="group"
          aria-labelledby={`${base}-pos`}
        >
          <button
            type="button"
            aria-pressed={advanced.positions.length === 0}
            onClick={() => update(() => ({ positions: [] }))}
          >
            {t("ranking.allPositions")}
          </button>
          {POSITIONS.map(([key, label]) => {
            const on = advanced.positions.includes(key);
            return (
              <button
                key={key}
                type="button"
                aria-pressed={on}
                onClick={() =>
                  update((a) => ({
                    positions: a.positions.includes(key)
                      ? a.positions.filter((p) => p !== key)
                      : [...a.positions, key],
                  }))
                }
              >
                {localizePositionBucket(label, t)}
              </button>
            );
          })}
        </div>
      </div>
      {scoreFilterReady && (
        <div className="advanced-field">
          <label className="advanced-label" htmlFor={`${base}-score`}>
            {t("filters.minScore")}
          </label>
          <NumberField
            id={`${base}-score`}
            className="advanced-input"
            min="0"
            max="100"
            step="1"
            placeholder={t("filters.minScorePlaceholder")}
            value={advanced.minScore}
            onChange={(minScore) =>
              update(() => ({
                minScore:
                  minScore != null && minScore >= 0 && minScore <= 100
                    ? minScore
                    : null,
                grade: null,
              }))
            }
          />
        </div>
      )}
      <PlanGate
        row
        feature="playerStats"
        title={[
          ...groups.map(([, , label]) => label),
          t("filters.period"),
        ].join(" · ")}
      >
        {groups.map(([key, choices, label, aria = label]) => (
          <div className="advanced-field" key={key}>
            <span className="advanced-label">{label}</span>
            <Segments
              label={aria}
              value={advanced[key]}
              items={choices.map(([value]) => [
                value,
                value === "all"
                  ? t("filters.role.all")
                  : t(`filters.${key}.${value}`),
              ])}
              onChange={(value) => update(() => ({ [key]: value }))}
            />
          </div>
        ))}
        <div className="advanced-field">
          <span className="advanced-label">{t("filters.period")}</span>
          <div className="advanced-dates">
            <label className="advanced-date">
              <input
                type="date"
                className="advanced-input"
                aria-label={t("filters.fromDateAria")}
                value={advanced.from}
                max={advanced.to || undefined}
                onChange={(e) =>
                  update((a) => filterPeriod(e.target.value, a.to))
                }
              />
              {!advanced.from && (
                <span hidden aria-hidden="true">
                  {t("filters.fromDateAria")}
                </span>
              )}
            </label>
            <span aria-hidden="true">→</span>
            <label className="advanced-date">
              <input
                type="date"
                className="advanced-input"
                aria-label={t("filters.toDateAria")}
                value={advanced.to}
                min={advanced.from || undefined}
                onChange={(e) =>
                  update((a) => filterPeriod(a.from, e.target.value))
                }
              />
              {!advanced.to && (
                <span hidden aria-hidden="true">
                  {t("filters.toDateAria")}
                </span>
              )}
            </label>
          </div>
        </div>
        <div className="advanced-field advanced-conditions">
          {!(used.size === 1 && used.has("passAccuracy")) && (
            <span className="advanced-label">
              {f.filters.basis === "total"
                ? t("players.basisTotal")
                : f.filters.basis === "per90"
                  ? t("filters.avgPer90")
                  : t("filters.avgPerMatch")}
            </span>
          )}
          {advanced.conditions.map((condition, index) => (
            <div className="advanced-condition" key={index}>
              <SelectPill
                className="advanced-select-pill"
                label={t("filters.statIndexAria", { index: index + 1 })}
                value={condition.key}
                options={CONDITION_METRICS.map(([key, label]) => ({
                  value: key,
                  disabled: key !== condition.key && used.has(key),
                  label:
                    key === "passAccuracy"
                      ? t("filters.passAccuracyPct")
                      : key === "xg" || key === "xa"
                        ? label
                        : localizeMetricLabel(key, t, label),
                }))}
                onChange={(key) => edit(index, { key })}
              />
              <span aria-hidden="true">≥</span>
              <NumberField
                className="advanced-input"
                aria-label={t("filters.statMinAria", { index: index + 1 })}
                min="0"
                step="any"
                required
                value={condition.min}
                onChange={(min) => min !== null && edit(index, { min })}
              />
              <button
                type="button"
                className="advanced-remove"
                aria-label={t("filters.removeConditionAria", {
                  index: index + 1,
                })}
                onClick={() => edit(index)}
              >
                <Icon name="close" />
              </button>
            </div>
          ))}
          {advanced.conditions.length < MAX_CONDITIONS && (
            <button
              type="button"
              className="inline-link advanced-add"
              onClick={add}
            >
              {t("filters.addCondition")}
            </button>
          )}
        </div>
      </PlanGate>
    </div>
  );
}
