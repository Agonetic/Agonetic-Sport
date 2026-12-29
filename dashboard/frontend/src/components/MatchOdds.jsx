"use client";
import React, { lazy, Suspense } from "react";
import { isUpcomingForOdds, useMatchOdds } from "../services/forecasts.js";

const Market = lazy(() => import("./tools/Market.jsx"));

/** A coming match's odds beside our forecast. Without odds: nothing, not an empty block. */
export default function MatchOdds({ match }) {
  const odds = useMatchOdds(match?.id, isUpcomingForOdds(match));
  if (!odds?.bookmakers?.length) return null;
  return (
    <Suspense fallback={null}>
      <Market {...{ match, odds }} />
    </Suspense>
  );
}
