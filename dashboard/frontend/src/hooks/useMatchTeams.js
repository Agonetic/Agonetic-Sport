/**
 * The two teams' figures of a match's advanced data. The whole of it opens with the analyses' plan
 * (dashboard/shared/plan-access.js); without the plan, the three figures of the summary, on a public read of their own.
 */
import { useFootball } from "./FootballContext.jsx";
import { useAccess } from "./useAccess.js";
import useMatchSection from "./useMatchSection.js";
import { resolveBootstrapResource } from "../services/bootstrap-manifest.js";
import {
  matchReadSource,
  matchResourceKey,
} from "../services/match-resources.js";
import { useResourceBootstrap } from "../services/resource-bootstrap.js";

export default function useMatchTeams(match) {
  const access = useAccess("matchAnalysis");
  return useMatchSection(
    match,
    access === "open" ? "advanced" : "territory",
    access !== "pending",
  );
}

/** The same teams for the summary. Its three figures, public, came with the page (server/entity-bootstrap.js): they are
 * drawn at once, while the visitor's plan is looked up and until the plan's own read is there. */
export function useSummaryTeams(match) {
  const { data } = useMatchTeams(match);
  const { manifest, client, configured } = useFootball();
  const brought = resolveBootstrapResource(
    useResourceBootstrap(),
    matchResourceKey(
      manifest || client,
      "section",
      match,
      "territory",
      matchReadSource(manifest, configured),
      0,
    ),
  );
  return data?.teams || brought?.data?.teams;
}
