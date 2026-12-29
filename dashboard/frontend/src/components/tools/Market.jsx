"use client";
// « Agonetic face aux bookmakers »: our chances beside theirs, then their prices. Failure modes: docs/FAILURE_MODES_TOOLS.md
// section 13. French law asks every page that shows gambling operators' offers to carry the prevention message (`market.warning`).
import React from "react";
import { useI18n } from "../../i18n/I18nProvider.jsx";
import { useTools } from "../../i18n/tools.js";
import { matchForecast } from "../../services/cup-matches.js";
import { marketGap, readOn } from "../../services/market.js";
import { clubLabel } from "../HomeCommon.jsx";
import ToolView, { Verdict } from "../ToolView.jsx";
import { Block, fmt, percent } from "../analysis-kit.jsx";

const SIDES = ["home", "draw", "away"];

function Chances({ odds, name }) {
  const { tl } = useTools();
  const max = Math.max(
    ...SIDES.flatMap((side) => [odds.vega[side], odds.market[side]]),
  );
  return (
    <div className="tool-market">
      {SIDES.map((side) => (
        <div key={side} data-side={side}>
          <strong className="an-cut">{name(side)}</strong>
          {[
            ["Agonetic", odds.vega[side]],
            [tl("market.books"), odds.market[side]],
          ].map(([who, p]) => (
            <p key={who}>
              <span className="an-cut">{who}</span>
              <span>
                <i style={{ width: `${(100 * p) / max}%` }} />
              </span>
              <b>{percent(p)}</b>
            </p>
          ))}
        </div>
      ))}
    </div>
  );
}

function Prices({ odds }) {
  const { tl } = useTools();
  return (
    <table className="tool-compared tool-prices">
      <thead>
        <tr>
          <th scope="col">{tl("market.operator")}</th>
          <th scope="col">1</th>
          <th scope="col">{tl("market.draw")}</th>
          <th scope="col">2</th>
        </tr>
      </thead>
      <tbody>
        {odds.bookmakers.map((b) => (
          <tr key={b.key}>
            <th scope="row">{b.name}</th>
            {SIDES.map((side) => {
              const Price = b[side] === odds.best[side] ? "b" : "span";
              return (
                <td
                  key={side}
                  title={tl("market.opening", {
                    value: fmt(b.opening[side], 2),
                  })}
                >
                  <Price>{fmt(b[side], 2)}</Price>
                </td>
              );
            })}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function MarketTool({ match, odds }) {
  const { t, locale } = useI18n();
  const { tl } = useTools();
  const compared = Boolean(
      matchForecast(odds.vega) && matchForecast(odds.market),
    ),
    gap = marketGap(odds.vega, odds.market),
    read = readOn(odds.bookmakers),
    name = (side) =>
      side === "draw" ? t("filters.result.draw") : clubLabel(match[side].name);
  const [title, text] = !compared
    ? [tl("market.only"), tl("market.onlyNote")]
    : !gap
      ? [tl("market.agree"), tl("market.agreeNote")]
      : [
          tl(`market.more.${gap.side === "draw" ? "draw" : "win"}`, {
            team: name(gap.side),
          }),
          tl("market.gap", {
            vega: percent(gap.vega),
            market: percent(gap.market),
          }),
        ];
  return (
    <>
      <Verdict title={title}>{text}</Verdict>
      <div className="an-grid" data-even="true">
        {compared && (
          <Block title={tl("market.chances")}>
            <Chances {...{ odds, name }} />
            <p className="an-note">{tl("market.chancesNote")}</p>
          </Block>
        )}
        <Block title={tl("market.prices")}>
          <Prices odds={odds} />
          {read && (
            <p className="an-note">
              {tl("market.pricesNote", {
                date: read.toLocaleDateString(locale, {
                  day: "numeric",
                  month: "long",
                  timeZone: "Europe/Paris",
                }),
              })}
            </p>
          )}
        </Block>
      </div>
      <p className="an-note">{tl("market.warning")}</p>
    </>
  );
}

/** `odds`: the answer of /api/forecasts/odds, with at least one bookmaker. */
export default function Market(props) {
  return (
    <ToolView name="market" teams>
      <MarketTool {...props} />
    </ToolView>
  );
}
