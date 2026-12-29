"use client";
// What the views of the Scouting tab share: their words and figures, and the tile.
import { useCallback } from "react";
import { useI18n } from "../i18n/I18nProvider.jsx";
import { formatLocalizedNumber } from "../i18n/details-client.js";
import { useTools } from "../i18n/tools.js";
import s from "./PlayerScouting.module.css";

export function useScoutWords() {
  const { locale, t, td } = useI18n();
  const { tl, ready, failed, retry } = useTools();
  const w = useCallback((key, vars) => tl(`scout.${key}`, vars), [tl]);
  const number = (value, digits = 0) =>
    value == null ? "–" : formatLocalizedNumber(value, digits, locale);
  const signed = (value, digits = 1) =>
    `${value > 0 ? "+" : value < 0 ? "−" : ""}${number(Math.abs(value), digits)}`;
  const share = (value) =>
    value > 0 && value < 0.01 ? "< 1 %" : `${number(100 * value)} %`;
  return { w, number, signed, share, locale, t, td, ready, failed, retry };
}

export function Tile({ title, aside, className = "", children }) {
  return (
    <section className={`${s.tile} ${className}`}>
      {(title || aside) && (
        <header>
          <h3>{title}</h3>
          {aside && <span>{aside}</span>}
        </header>
      )}
      {children}
    </section>
  );
}
