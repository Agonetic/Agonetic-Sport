/**
 * Silent background auto-refresh for linked `live_api` Fantasy leagues
 * (FPL, Liga Portugal, Saudi Pro League, Eliteserien, Allsvenskan, Cartola FC, Fantrax).
 *
 * Dynamically imported by `PreferencesSync` only when at least one linked live league
 * is missing from localStorage (new device) or older than `FANTASY_AUTO_SYNC_TTL_MS` (6 h).
 * Non-fantasy visitors never load this module or trigger any network call.
 */
import { syncFantasyProvider } from "./fantasy-client.js";
import { readFantasyLinks } from "./local-preferences.js";
import {
  cleanFantasySquad,
  FANTASY_AUTO_SYNC_RETRY_MS,
  FANTASY_AUTO_SYNC_TTL_MS,
  fantasyWatchlistChanged,
  readFantasySquads,
  staleLiveFantasyTargets,
  syncSquadToResearchLists,
  writeFantasySquads,
} from "./fantasy-squads.js";

const ATTEMPTS_KEY = "vega.fantasy.autosync.v1";
const inFlight = new Set();
const memoryAttempts = {};

function readAttempts() {
  const out = { ...memoryAttempts };
  try {
    const raw = window.sessionStorage.getItem(ATTEMPTS_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
        for (const [k, v] of Object.entries(parsed)) {
          if (typeof v === "number" && Number.isFinite(v)) {
            out[k] = Math.max(out[k] || 0, v);
          }
        }
      }
    }
  } catch {}
  return out;
}

function recordAttempt(attemptKey, ts) {
  memoryAttempts[attemptKey] = ts;
  try {
    const current = readAttempts();
    current[attemptKey] = ts;
    // Keep sessionStorage map tiny (prune entries > 24h old).
    const cutoff = ts - 24 * 60 * 60 * 1000;
    const pruned = Object.fromEntries(
      Object.entries(current).filter(
        ([, v]) => typeof v === "number" && v >= cutoff,
      ),
    );
    window.sessionStorage.setItem(ATTEMPTS_KEY, JSON.stringify(pruned));
  } catch {}
}

/**
 * Refreshes every stale linked live-API fantasy squad sequentially in the background.
 * Pure dependencies are injectable for deterministic unit tests.
 */
export async function runFantasyAutoSync({
  season = "",
  readLinks = readFantasyLinks,
  readSquads = readFantasySquads,
  writeSquads = writeFantasySquads,
  getResearchData = () => null,
  updateResearch = null,
  syncFn = syncFantasyProvider,
  getAttempts = readAttempts,
  setAttempt = recordAttempt,
  now = () => Date.now(),
  ttlMs = FANTASY_AUTO_SYNC_TTL_MS,
  retryMs = FANTASY_AUTO_SYNC_RETRY_MS,
  onWatchlistUpdated = null,
} = {}) {
  const initialTargets = staleLiveFantasyTargets(readLinks(), readSquads(), {
    now: now(),
    ttlMs,
    retryMs,
    attemptedAt: getAttempts(),
  });

  const synced = [];
  const skipped = [];

  for (const target of initialTargets) {
    const key = `${target.providerId}:${target.teamId}`;
    if (inFlight.has(key)) {
      skipped.push(target.providerId);
      continue;
    }

    // Re-check fresh localStorage right before fetching (handles cross-tab refreshes or disconnects).
    const before = readSquads();
    const liveTargets = staleLiveFantasyTargets(readLinks(), before, {
      now: now(),
      ttlMs,
      retryMs,
      attemptedAt: getAttempts(),
    });
    const stillNeeded = liveTargets.find(
      (item) =>
        item.providerId === target.providerId && item.teamId === target.teamId,
    );
    if (!stillNeeded) {
      skipped.push(target.providerId);
      continue;
    }

    const revision = JSON.stringify(before?.[target.providerId]);
    inFlight.add(key);
    setAttempt(key, now());
    try {
      const res = await syncFn({
        providerId: stillNeeded.providerId,
        teamId: stillNeeded.teamId,
        subTeamId: stillNeeded.subTeamId || "",
        season,
      });

      if (!res?.ok || res.needsTeamSelection) {
        skipped.push(stillNeeded.providerId);
        continue;
      }

      // A manual refresh can replace the same team while this request is pending.
      const latestLinks = readLinks();
      const currentSquads = readSquads();
      if (
        !latestLinks ||
        latestLinks[stillNeeded.providerId] !== stillNeeded.teamId ||
        JSON.stringify(currentSquads?.[target.providerId]) !== revision
      ) {
        skipped.push(stillNeeded.providerId);
        continue;
      }

      const clean = cleanFantasySquad(stillNeeded.providerId, {
        ...res,
        syncedAt: res.syncedAt || new Date(now()).toISOString(),
      });
      if (!clean) {
        skipped.push(stillNeeded.providerId);
        continue;
      }

      writeSquads({ ...currentSquads, [stillNeeded.providerId]: clean });

      if (typeof updateResearch === "function") {
        const currentResearch =
          typeof getResearchData === "function" ? getResearchData() : null;
        if (
          fantasyWatchlistChanged(
            currentResearch,
            stillNeeded.providerId,
            clean,
            season,
          )
        ) {
          updateResearch((prev) =>
            syncSquadToResearchLists(
              prev,
              stillNeeded.providerId,
              clean,
              season,
            ),
          );
          if (typeof onWatchlistUpdated === "function")
            onWatchlistUpdated(stillNeeded.providerId);
        }
      }

      synced.push(stillNeeded.providerId);
    } catch {
      skipped.push(stillNeeded.providerId);
    } finally {
      inFlight.delete(key);
    }
  }

  return { synced, skipped };
}
