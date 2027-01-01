"use client";
// Hold space for the strip and preview until the first reads settle so later cards don't shift.
import React from "react";
import MatchPreview, { PreviewStrip } from "./MatchPreview.jsx";
import { useMatchContext } from "./MatchContext.jsx";
import { useUpcomingAbsences } from "./Absences.jsx";
import { PreviewStripPlaceholder } from "./MatchReserved.jsx";
import { Skeleton } from "./UI.jsx";
import {
  isUpcomingForOdds,
  useMatchForecast,
  useMatchOdds,
  useMatchWinProbability,
} from "../services/forecasts.js";
import { useMatchPreviewInsights } from "../services/match-preview-insights.js";
import { useResourceState } from "../services/resources.js";
import {
  PLACE_HOLD_MS,
  anyPending,
  forecastKey,
  useHoldWindow,
} from "../services/match-reserve.js";
import { useI18n } from "../i18n/I18nProvider.jsx";
import { useDepth } from "../hooks/useAccess.js";

// Start the preview reads in parallel. The cards reuse the same cache entries on mount.
function usePreviewReads(match) {
  useMatchForecast(match.id);
  const { depth } = useDepth("matchScores");
  useUpcomingAbsences(match);
  // Nothing waits for these two: their blocks are lower in the preview, or in its own code's next piece.
  useMatchWinProbability(match.id);
  useMatchOdds(match, isUpcomingForOdds(match));
  return {
    forecast: useResourceState(forecastKey(match.id, depth)),
    context: useMatchContext(match),
    insights: useMatchPreviewInsights(match.id),
    open: useHoldWindow(match.id),
  };
}

// The strip only needs the forecast and both clubs' season data.
export function HeldPreviewStrip({ match }) {
  const { forecast, context } = usePreviewReads(match);
  const open = useHoldWindow(match.id, PLACE_HOLD_MS);
  return open && anyPending(forecast, context) ? (
    <PreviewStripPlaceholder />
  ) : (
    <PreviewStrip match={match} />
  );
}

/** Waiting for the profiles avoids briefly showing the face-to-face figures before they arrive. */
export default function HeldMatchPreview({ match }) {
  const { td } = useI18n();
  const { forecast, context, insights, open } = usePreviewReads(match);
  return open && anyPending(forecast, context, insights) ? (
    <Skeleton
      data-page-loading=""
      label={td("match.preview.loading")}
      lines={6}
    />
  ) : (
    <MatchPreview match={match} />
  );
}
