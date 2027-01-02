"use client";
import React, { useEffect, useId, useRef, useState } from "react";
import { useFootball } from "../hooks/FootballContext.jsx";
import SeasonSelect from "./SeasonSelect.jsx";
import Icon from "./Icon.jsx";
import { PlanPill } from "./PlanGate.jsx";
import { useAccess } from "../hooks/useAccess.js";
import { useI18n } from "../i18n/I18nProvider.jsx";
import { formatShortIsoDate } from "../i18n/formatters.js";
import {
  readSeasonAhead,
  readSeasonBefore,
} from "../services/player-season-ahead.js";
import styles from "./PlayerProfileFilters.module.css";

/** The player's one bar of choices: season, period (a button that opens the two
 *  dates), then what the tab adds (`after`: competitions, comparison groups), with
 *  the comparison's status line under it. `period={false}`: a tab that ignores
 *  season and dates shows only its groups. `children` replaces the season. `levels`:
 *  the tab compares him with the clubs of his level (player-season-ahead.js). */
export default function PlayerProfileFilters({
  children,
  period = true,
  after,
  status,
  levels = false,
}) {
  const f = useFootball();
  const { td, locale } = useI18n();
  const fmtDate = (value) => (value ? formatShortIsoDate(value, locale) : "…");
  const [open, setOpen] = useState(false);
  const locked = useAccess("playerStats") !== "open";
  const editable = period && !locked;
  const [left, setLeft] = useState(0);
  const barRef = useRef(null),
    buttonRef = useRef(null),
    panelRef = useRef(null);
  const fromId = useId(),
    toId = useId(),
    panelId = useId();
  const from = f.filters?.advanced?.from || "",
    to = f.filters?.advanced?.to || "";
  const update = (patch) =>
    f.setFilters((current) => ({
      ...current,
      advanced: { ...current.advanced, ...patch },
    }));
  useEffect(() => {
    if (!open) return;
    if (!editable) {
      setOpen(false);
      return;
    }
    const close = (event) => {
      if (
        !panelRef.current?.contains(event.target) &&
        !buttonRef.current?.contains(event.target)
      )
        setOpen(false);
    };
    const escape = (event) => {
      if (event.key === "Escape") {
        setOpen(false);
        buttonRef.current?.focus();
      }
    };
    document.addEventListener("pointerdown", close);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", close);
      document.removeEventListener("keydown", escape);
    };
  }, [open, editable]);
  const toggle = () => {
    // The panel opens under the button, kept inside the bar.
    const bar = barRef.current?.getBoundingClientRect(),
      button = buttonRef.current?.getBoundingClientRect();
    if (bar && button)
      setLeft(Math.max(0, Math.min(button.left - bar.left, bar.width - 300)));
    setOpen((value) => !value);
  };
  if (!period && !after) return null;
  const seasons = (f.manifest?.seasons || []).map((season) => season.id);
  // § 87: the bar on the title's line is one track of the home (Saison · Période · Compétitions · Comparer à). A
  // caller that brings its own choices (`children`, the history's statistics) keeps them as they are.
  const track = children === undefined;
  return (
    <div
      className={`${styles.bar}${track ? ` ${styles.onTitle}` : ""}`}
      ref={barRef}
    >
      <div
        className={
          track ? `home-settings player-bar ${styles.track}` : styles.filters
        }
        role="group"
        aria-label={td("player.filter.aria")}
      >
        {period &&
          (children ?? (
            <SeasonSelect
              bare
              value={f.season}
              seasons={seasons}
              onOpen={() =>
                readSeasonBefore(f, f.entityId, seasons, { levels })
              }
              onChange={(season) => {
                readSeasonAhead(f, f.entityId, season, { levels });
                f.changeSeason(season);
              }}
            />
          ))}
        {period && locked && (
          <PlanPill
            feature="playerStats"
            label={td("player.filter.period")}
            className={
              track ? `home-settings-segment ${styles.period}` : styles.pill
            }
          >
            <span>{td("player.filter.period")}</span>
            <b>{td("player.filter.fullSeason")}</b>
          </PlanPill>
        )}
        {editable && (
          <button
            ref={buttonRef}
            type="button"
            className={
              track ? `home-settings-segment ${styles.period}` : styles.pill
            }
            aria-expanded={open}
            aria-controls={panelId}
            data-active={Boolean(from || to) || undefined}
            onClick={toggle}
          >
            <span>{td("player.filter.period")}</span>
            <b>
              {from || to
                ? `${fmtDate(from)} – ${fmtDate(to)}`
                : td("player.filter.fullSeason")}
            </b>
            <Icon name="chevron" className="home-settings-chevron" />
          </button>
        )}
        {after}
      </div>
      {editable && open && (
        <div
          id={panelId}
          ref={panelRef}
          className={styles.panel}
          role="dialog"
          aria-label={td("player.filter.period")}
          style={{ "--panel-left": `${left}px` }}
        >
          <div className={styles.field}>
            <label htmlFor={fromId}>{td("player.filter.from")}</label>
            <input
              id={fromId}
              type="date"
              value={from}
              max={to || undefined}
              onChange={(event) => update({ from: event.target.value })}
            />
          </div>
          <div className={styles.field}>
            <label htmlFor={toId}>{td("player.filter.to")}</label>
            <input
              id={toId}
              type="date"
              value={to}
              min={from || undefined}
              onChange={(event) => update({ to: event.target.value })}
            />
          </div>
          {(from || to) && (
            <button
              className={styles.clear}
              type="button"
              onClick={() => update({ from: "", to: "" })}
            >
              {td("player.filter.fullSeason")}
            </button>
          )}
        </div>
      )}
      {status}
    </div>
  );
}
