/**
 * One family of a match (/api/matches/{id}/{family}: lineups, lineups/probable, events, players,
 * stats, momentum, heatmaps, advanced, advanced/players, advanced/network…), read through the
 * page's client and shared with the match sections that read it too: its `data`, or null.
 * `every` (ms): while set, the family is read again at that pace (the page hidden, it waits).
 * `read`: the same as { value, error, retry } for Missing (components/UI.jsx); there, a family that the match does not
 * have is no error.
 */
import { useEffect } from "react";
import { useFootball } from "./FootballContext.jsx";
import { useResource } from "../services/resources.js";
import {
  matchReadSource,
  matchResourceKey,
  worthAnotherTry,
} from "../services/match-resources.js";

const ABSENT = /NOT_(FOUND|COLLECTED)$/;

export default function useMatchSection(
  match,
  section,
  enabled = true,
  { every = 0 } = {},
) {
  const f = useFootball();
  const active = Boolean(enabled && match?.id && f.statusKnown && f.client);
  const resource = useResource(
    matchResourceKey(
      f.manifest || f.client,
      "section",
      match,
      section,
      matchReadSource(f.manifest, f.configured),
      0,
    ),
    async ({ signal, force }) => {
      // A timed read, retry or final whistle must also bypass the client's kept answer.
      const refresh =
        force ||
        worthAnotherTry(f.client.payloads?.get(`${match.id}:${section}`));
      const entry =
        (await f.client.ensureEndpoint(match, section, refresh, { signal })) ||
        f.client.payloads.get(`${match.id}:${section}`);
      if (entry?.error) throw new Error(entry.error);
      return entry;
    },
    active,
  );
  const { retry } = resource;
  useEffect(() => {
    if (!every || !active) return undefined;
    const timer = setInterval(() => {
      if (document.visibilityState === "hidden") return;
      void retry();
    }, every);
    return () => clearInterval(timer);
  }, [every, active, retry]);
  const data = resource.value?.data ?? null;
  const code = f.client?.payloads?.get(`${match?.id}:${section}`)?.code;
  return {
    ...resource,
    data,
    read: {
      value: resource.loading ? undefined : data,
      error: Boolean(resource.error) && !ABSENT.test(code || ""),
      retry,
    },
  };
}
