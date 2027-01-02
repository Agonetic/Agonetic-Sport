"use client";
/* The head of a club's or a nation's page (FAILURE_MODES § 86, piste B of https://claude.ai/artifact/FV91Edw3nwSudoP9sTx5yS,
 * hugo, 27 Nov 2026, 20 h 50): what the identity column said first, across the page. The crest and the name, a line
 * under them, the home's bar at the right (the page gives its segments, then its actions), six figures under them.
 * The veil is shaded from its top left with the team's colour, read from its crest (the match page's reading). */
import React from "react";
import useCrestColours from "../hooks/useCrestColours.js";
import IfOld from "./IfOld.jsx";
import { line as grey } from "./skeleton-line.jsx";

/** What a page kept too long shows in grey before its code, else `shown`. */
const dated = ({ key, until }, shown, instead) =>
  until ? (
    <>
      <IfOld resource={until} name={key} asks="">
        {instead}
      </IfOld>
      <span>{shown}</span>
    </>
  ) : (
    shown
  );

/**
 * `figures`: [{ key, label, value, note, tone, lead, pending }]; `value` may be a node (the form's marks), and
 * `pending` keeps the place of one still read. `until`: the page's resource that says until when its HTML may show this
 * one (IfOld.jsx).
 */
export const TeamFigures = ({ figures }) => (
  <dl className="team-hero-figs">
    {figures.map((fig) => (
      <div
        key={fig.key || fig.label}
        className={`team-fig${fig.lead ? " team-fig-lead" : ""}${fig.form ? " team-fig-form" : ""}`}
      >
        <dt>{fig.label}</dt>
        <dd>
          {fig.pending ? grey(64, 26) : dated(fig, fig.value, grey(64, 26))}
        </dd>
        {fig.pending ? (
          <small>{grey(90)}</small>
        ) : (
          fig.note && (
            <small className={fig.tone ? `team-fig-${fig.tone}` : undefined}>
              {dated(fig, fig.note, grey(90))}
            </small>
          )
        )}
      </div>
    ))}
  </dl>
);

export function TeamIdentity({ mark, name, sub }) {
  const parts = sub.filter(Boolean);
  return (
    <div className="team-hero-who">
      <div className="team-hero-mark">{mark}</div>
      <div className="team-hero-words">
        <h1 className="team-hero-name">{name}</h1>
        {parts.length > 0 && (
          <p className="team-hero-sub">
            {parts.map((part, i) => (
              <span key={i}>{part}</span>
            ))}
          </p>
        )}
      </div>
    </div>
  );
}

/** `figures`: as TeamFigures, or what stands in their place. */
export default function TeamHero({
  mark,
  name,
  sub = [],
  segments,
  actions,
  figures = [],
  tintOf,
  watermark = false,
  label,
}) {
  const colours = useCrestColours(tintOf || null, null, { charts: false });
  const style = colours["--home"]
    ? { "--team-tint": colours["--home"] }
    : undefined;
  return (
    <header className="team-hero" style={style} aria-label={label}>
      <div className="team-hero-top">
        {watermark && (
          <span className="team-hero-watermark" aria-hidden="true">
            {mark}
          </span>
        )}
        <TeamIdentity mark={mark} name={name} sub={sub} />
        <div className="team-hero-bar">
          {segments && (
            <div className="home-settings team-hero-track">{segments}</div>
          )}
          {actions && <div className="team-hero-actions">{actions}</div>}
        </div>
      </div>
      {Array.isArray(figures)
        ? figures.length > 0 && <TeamFigures figures={figures} />
        : figures}
    </header>
  );
}
