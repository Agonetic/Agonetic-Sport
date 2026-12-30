"use client";
// « Prévu et réel »: a played match's forecast beside what happened. Figures: services/forecast-check.js;
// failure modes: docs/FAILURE_MODES_TOOLS.md section 13.
import React, { useMemo } from "react";
import { Check, X } from "lucide-react";
import { useI18n } from "../../i18n/I18nProvider.jsx";
import { useTools } from "../../i18n/tools.js";
import { forecastCheck, odds10 } from "../../services/forecast-check.js";
import { clubLabel } from "../HomeCommon.jsx";
import ToolView, { Verdict } from "../ToolView.jsx";
import { Empty, Skeleton } from "../UI.jsx";
import { Block, Crest, fmt, percent } from "../analysis-kit.jsx";

const SIDES = ["home", "draw", "away"];

/** Whether the likelier of two outcomes is the one that happened. */
function Mark({ right }) {
  const { tl } = useTools();
  const Icon = right ? Check : X;
  return (
    <>
      <Icon size={15} strokeWidth={2.4} aria-hidden="true" />
      <span className="sr-only">
        {tl(right ? "check.right" : "check.wrong")}
      </span>
    </>
  );
}

function Compared({ check, name }) {
  const { tl } = useTools();
  const { chances, actual, final, rates, over, both, likely, exact } = check,
    top = SIDES.reduce((a, b) => (chances[b] > chances[a] ? b : a)),
    yes = (hit) => tl(hit ? "check.yes" : "check.no"),
    score = ([a, b]) => `${a}–${b}`;
  const rows = [
    [
      tl(check.extra ? "check.result90" : "check.result"),
      `${name(top)} · ${percent(chances[top])}`,
      name(actual),
      top === actual,
    ],
    rates && [
      tl("check.goals"),
      rates.map((n) => fmt(n, 1)).join(" – "),
      final.join(" – "),
    ],
    likely && [
      tl("check.score"),
      `${score(likely.score)} · ${percent(likely.p)}`,
      `${score(final)}${exact === null ? "" : ` · ${percent(exact)}`}`,
      score(likely.score) === score(final),
    ],
    ...[
      ["check.over", over],
      ["check.both", both],
    ].map(
      ([key, v]) =>
        v && [tl(key), percent(v.p), yes(v.hit), v.p >= 0.5 === v.hit],
    ),
  ].filter(Boolean);
  return (
    <table className="tool-compared">
      <thead>
        <tr>
          <th />
          <th scope="col">{tl("check.said")}</th>
          <th scope="col">{tl("check.real")}</th>
        </tr>
      </thead>
      <tbody>
        {rows.map(([label, said, real, right]) => (
          <tr key={label}>
            <th scope="row">{label}</th>
            <td>{said}</td>
            <td data-right={right}>
              {right !== undefined && <Mark right={right} />}
              <b>{real}</b>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Path({ check, match, scorers }) {
  const { tl } = useTools();
  return (
    <>
      <div className="an-rows tool-goals">
        {check.goals.map((goal, i) => {
          const by = scorers?.find((row) => row.score === goal.label)?.player;
          return (
            <div
              className="an-row"
              key={goal.label}
              data-side={goal.side}
              data-on={i === check.turning || undefined}
            >
              <span>{goal.at}′</span>
              <Crest team={match[goal.side]} />
              <span>
                <strong className="an-cut">
                  {goal.label}
                  {by && ` · ${by.split(" ").at(-1)}`}
                </strong>
                {i === check.turning && <small>{tl("check.biggest")}</small>}
              </span>
              <span className="tool-three" aria-hidden="true">
                {goal.after &&
                  SIDES.map((side) => (
                    <i
                      key={side}
                      style={{ flex: Math.max(0.001, goal.after[side]) }}
                    />
                  ))}
              </span>
              <output>
                {goal.to === null
                  ? "–"
                  : goal.to > goal.from
                    ? `${percent(goal.from)} → ${percent(goal.to)}`
                    : percent(goal.to)}
              </output>
            </div>
          );
        })}
      </div>
      <p className="an-note">{tl("check.pathNote")}</p>
    </>
  );
}

function CheckTool({ match, past, waiting, scorers, onReplay }) {
  const { t, td, locale } = useI18n();
  const { tl } = useTools();
  const check = useMemo(() => forecastCheck(past, match), [past, match]);
  const name = (side) =>
    side === "draw" ? t("filters.result.draw") : clubLabel(match[side].name);
  const replay = onReplay && (
    <button type="button" className="an-text" data-rewind="" onClick={onReplay}>
      ▷ {td("match.vx.rewind")}
    </button>
  );
  if (!check)
    return waiting ? (
      <Skeleton label={td("match.loadingAnalyses")} lines={8} />
    ) : (
      <>
        <Empty>{tl("check.none")}</Empty>
        {replay}
      </>
    );
  const { chances, actual, rank } = check,
    [times, of] = odds10(check.chance),
    fitted = Date.parse(past.model?.fittedAt);
  return (
    <>
      <Verdict
        title={tl(`check.${rank}.${actual === "draw" ? "draw" : "win"}`, {
          team: name(actual),
        })}
        tools={replay}
      >
        {tl("check.chance", { chance: percent(check.chance), times, of })}
      </Verdict>
      <div className="tool-chances">
        {SIDES.map((side) => (
          <div
            key={side}
            data-side={side}
            data-real={side === actual || undefined}
            style={{ flexGrow: Math.max(0.12, chances[side]) }}
          >
            <b>{percent(chances[side])}</b>
            <span className="an-cut">{name(side)}</span>
            <i aria-hidden="true" />
          </div>
        ))}
      </div>
      <div className="an-grid" data-even="true">
        <Block title={tl("check.table")}>
          <Compared check={check} name={name} />
        </Block>
        {check.goals.length > 0 && (
          <Block title={tl("check.path")}>
            <Path {...{ check, match, scorers }} />
          </Block>
        )}
      </div>
      {Number.isFinite(fitted) && (
        <p className="an-note">
          {tl("check.note", {
            date: new Date(fitted).toLocaleDateString(locale, {
              day: "numeric",
              month: "long",
              year: "numeric",
              timeZone: "Europe/Paris",
            }),
          })}
        </p>
      )}
    </>
  );
}

/** `past`: the live model's answer for the match; `scorers`: the goals with their names; `onReplay`: opens the replay. */
export default function ForecastCheck(props) {
  return (
    <ToolView name="check" teams>
      <CheckTool {...props} />
    </ToolView>
  );
}
