"use client";
import { useEffect, useRef, useState } from "react";
import {
  applyLive,
  liveConfigured,
  missing,
  newer,
  peekLiveMatch,
  peekLiveScore,
  pendingLiveScores,
  readLive,
  readLiveScores,
  rememberLiveMatch,
  subscribeLive,
} from "../services/live-client.js";
import {
  REFRESH_MS,
  initialSettings,
  useLiveSettings,
  visible,
} from "./useLiveSettings.js";

// After a gap or 503, the full read is retried with bounded attempts (CloudFront 2 s).
const RETRY_MS = 2_000,
  RETRIES = 3,
  MAX_PENDING = 100,
  PROBE_CAP_MS = 1_800;

const isTerminalSettled = (doc, scoreOnly = false) => {
  if (!doc) return false;
  const f = doc.families;
  if (doc.status === "abandoned") return f?.score === "core";
  if (doc.status !== "finished") return false;
  if (scoreOnly) return f?.score === "core";
  return f?.score === "core" && f?.events === "core" && f?.stats === "core";
};

/** Live state plus initial-probe status `{ data, settling }` (GH #399, LP-09).
 * Synchronously seeds from the warm in-memory live cache when navigating from Home/Calendar,
 * eliminating the pre-match flash and wasted preview requests. */
export function useLiveMatchState(id, enabled, { scoreOnly = false } = {}) {
  const wanted = Boolean(enabled && id);
  const onlyScore = Boolean(scoreOnly);
  const readSeed = (matchId, cfg) => {
    if (!wanted || !liveConfigured(cfg)) return null;
    const opts = { origin: cfg.origin };
    return onlyScore
      ? typeof peekLiveScore === "function"
        ? peekLiveScore(matchId, opts)
        : null
      : typeof peekLiveMatch === "function"
        ? peekLiveMatch(matchId, opts)
        : null;
  };
  const [config, setConfig] = useState(() => initialSettings(wanted));
  const [state, setState] = useState(() => readSeed(id, config));
  // Deterministic across SSR & cold hydration (no window check): both initialize settling=true when wanted
  // and unseeded, avoiding SSR/client hydration mismatch; capped by PROBE_CAP_MS in effect below.
  const [settling, setSettling] = useState(() => Boolean(wanted && !state));
  useEffect(() => {
    if (!wanted || !settling) return undefined;
    const cap = setTimeout(() => setSettling(false), PROBE_CAP_MS);
    return () => clearTimeout(cap);
  }, [wanted, settling, id]);
  const current = useRef(state);
  const opening = useRef(true);
  const settled = Boolean(
    state &&
    state.match === id &&
    !state._scoreOnlySeed &&
    isTerminalSettled(state, onlyScore),
  );
  const refused = useLiveSettings(wanted && !settled, setConfig, setSettling);
  const active = wanted && liveConfigured(config);
  useEffect(() => {
    if (!active) {
      current.current = null;
      setState(null);
      return undefined;
    }
    if (current.current?.match !== id) {
      const warm = readSeed(id, config);
      current.current = warm;
      setState(warm);
      // The page opens with the score its inline script wrote (services/live-first.js): the state is drawn with
      // the full read, in one go, or from that score alone when the read fails or takes too long (PROBE_CAP_MS).
      setSettling(!warm || (opening.current && warm._scoreOnlySeed === true));
    }
    opening.current = false;
    let live = true,
      timer = null,
      retry = null,
      activeRun = 0,
      loadSeq = 0,
      inFlightCount = 0,
      wantedRev = 0,
      runController = null,
      unsubscribe = () => {};
    const pending = new Map();
    const bufferMessage = (message) => {
      if (typeof message?.revision !== "number") return;
      pending.set(message.revision, message);
      if (pending.size > MAX_PENDING) {
        const oldest = Math.min(...pending.keys());
        pending.delete(oldest);
      }
    };
    const replayPending = (base, first = null) => {
      if (!base || (!first && pending.size === 0))
        return { state: base, gapRev: 0 };
      let next = base;
      let gapRev = 0;
      const ordered = [...pending.values()].sort(
        (a, b) => (a.revision ?? 0) - (b.revision ?? 0),
      );
      if (first) ordered.unshift(first);
      for (const msg of ordered) {
        const rev = msg.revision ?? 0;
        if (rev <= (next.revision ?? 0)) {
          pending.delete(rev);
        } else if (missing(next, msg)) {
          gapRev = Math.max(gapRev, rev);
        } else {
          const previous = next;
          next = applyLive(previous, msg);
          pending.delete(rev);
          // A score handover carries no corrected result. Verify it by HTTP
          // before settling either subscriber or applying any later deltas.
          if (
            next !== previous &&
            next.status === "finished" &&
            previous.families?.score !== "core" &&
            (!onlyScore || typeof readLiveScores === "function") &&
            Array.isArray(msg.families) &&
            msg.families.includes("score") &&
            !msg.state
          ) {
            handoffScoreRev = Math.max(handoffScoreRev, rev);
            handoffFallback = next;
            return { state: previous, gapRev, verifyScore: true };
          }
        }
      }
      return { state: next, gapRev };
    };
    const clearRetry = () => {
      if (retry != null) {
        clearTimeout(retry);
        retry = null;
      }
    };
    const scheduleRetry = (delay, fn) => {
      clearRetry();
      retry = setTimeout(() => {
        retry = null;
        fn();
      }, delay);
    };
    let handoffScoreRev = 0;
    let handoffFallback = null;
    const isSettled = (doc) =>
      Boolean(
        doc &&
        !doc._scoreOnlySeed &&
        isTerminalSettled(doc, onlyScore) &&
        handoffScoreRev === 0,
      );
    const set = (next) => {
      current.current = next;
      if (
        !onlyScore &&
        next &&
        !next._scoreOnlySeed &&
        typeof rememberLiveMatch === "function"
      ) {
        rememberLiveMatch(next, { origin: config?.origin });
      }
      setState(next);
      setSettling(false);
      if (isSettled(next)) stop();
    };
    if (
      !onlyScore &&
      !current.current &&
      typeof pendingLiveScores === "function"
    )
      pendingLiveScores(config.origin)?.then(
        () => {
          const late = live && !current.current && readSeed(id, config);
          if (!late) return;
          current.current = late;
          setState(late);
        },
        () => {},
      );
    const load = (atLeast = 0, attempt = 1) => {
      clearRetry();
      const run = activeRun;
      const seq = ++loadSeq;
      wantedRev = Math.max(wantedRev, atLeast);
      const target = wantedRev;
      const signal = runController?.signal;
      inFlightCount += 1;
      const fetchDoc = async () => {
        if (onlyScore && typeof readLiveScores === "function") {
          const batch = await readLiveScores({
            config,
            signal,
            force: atLeast > 0,
          });
          if (batch !== null) return batch.matches?.[id] ?? null;
        }
        return readLive(id, { config, signal });
      };
      return fetchDoc()
        .then((body) => {
          if (run === activeRun) inFlightCount = Math.max(0, inFlightCount - 1);
          if (!live || run !== activeRun) return;
          setSettling(false);
          if (body === null && seq !== loadSeq) return;
          if (
            handoffScoreRev > 0 &&
            body &&
            (body.revision ?? 0) >= handoffScoreRev
          ) {
            handoffScoreRev = 0;
            handoffFallback = null;
          }
          const genAdvanced = Boolean(
            Number.isFinite(body?.generation) &&
            Number.isFinite(current.current?.generation) &&
            body.generation > current.current.generation,
          );
          if (genAdvanced) {
            pending.clear();
            wantedRev = 0;
          }
          let next = newer(current.current, body) ? body : current.current;
          const replayed = replayPending(next);
          next = replayed.state;
          const gapRev = replayed.gapRev;
          if (gapRev > 0) wantedRev = Math.max(wantedRev, gapRev);
          if (next !== current.current) set(next);
          if (!live || run !== activeRun || seq !== loadSeq || isSettled(next))
            return;
          if (replayed.verifyScore) {
            load(handoffScoreRev, 1);
            return;
          }
          const rev = next?.revision ?? 0;
          const needed = Math.max(
            genAdvanced ? 0 : target,
            wantedRev,
            handoffScoreRev,
          );
          if (target === 0 && gapRev > rev) {
            load(needed, 1);
            return;
          }
          if (!next && pending.size > 0) {
            if (attempt < RETRIES) {
              const maxPending = Math.max(...pending.keys());
              scheduleRetry(RETRY_MS, () =>
                load(Math.max(needed, maxPending), attempt + 1),
              );
            } else wantedRev = 0;
            return;
          }
          const stillSeed = Boolean(next?._scoreOnlySeed && !onlyScore);
          if (next && !stillSeed && rev >= needed && handoffScoreRev === 0) {
            wantedRev = 0;
            return;
          }
          if (next && (stillSeed || rev < needed || handoffScoreRev > 0)) {
            if (attempt < RETRIES) {
              const delay =
                handoffScoreRev > 0 ? Math.max(RETRY_MS, 2_500) : RETRY_MS;
              scheduleRetry(delay, () => load(needed, attempt + 1));
            } else {
              wantedRev = 0;
              const fb = handoffFallback;
              handoffScoreRev = 0;
              handoffFallback = null;
              if (fb && newer(current.current, fb)) set(fb);
            }
          }
        })
        .catch((err) => {
          if (run === activeRun) inFlightCount = Math.max(0, inFlightCount - 1);
          if (!live || run !== activeRun || seq !== loadSeq) return;
          setSettling(false);
          if (err?.status === 503 && attempt < RETRIES) {
            scheduleRetry(err.retryAfterMs ?? RETRY_MS, () =>
              load(Math.max(target, wantedRev), attempt + 1),
            );
          } else if (handoffScoreRev > 0 && attempt < RETRIES) {
            scheduleRetry(Math.max(RETRY_MS, 2_500), () =>
              load(Math.max(target, handoffScoreRev), attempt + 1),
            );
          } else {
            wantedRev = 0;
            const fb = handoffFallback;
            handoffScoreRev = 0;
            handoffFallback = null;
            if (fb && newer(current.current, fb)) set(fb);
          }
        });
    };
    const onMessage = (message) => {
      if (
        !live ||
        !message ||
        message.match !== id ||
        isSettled(current.current)
      )
        return;
      if (current.current === null) {
        bufferMessage(message);
        if (typeof message.revision === "number") {
          wantedRev = Math.max(wantedRev, message.revision);
          if (inFlightCount === 0 && retry === null) load(message.revision, 1);
        }
        return;
      }
      if (missing(current.current, message)) {
        bufferMessage(message);
        wantedRev = Math.max(wantedRev, message.revision ?? 0);
        if (retry !== null || inFlightCount > 0) return;
        load(wantedRev, 1);
        return;
      }
      const replayed = replayPending(current.current, message);
      const next = replayed.state;
      if (replayed.verifyScore) {
        if (next !== current.current) set(next);
        load(handoffScoreRev, 1);
        return;
      }
      if (next !== current.current) {
        set(next);
        if (!live || isSettled(next)) return;
        if (replayed.gapRev > (next.revision ?? 0)) {
          wantedRev = Math.max(wantedRev, replayed.gapRev);
          if (retry === null && inFlightCount === 0) load(wantedRev, 1);
        }
      }
    };
    const onRefused = () => {
      if (live) refused(config);
    };
    const start = () => {
      if (timer || isSettled(current.current)) return;
      activeRun += 1;
      loadSeq = 0;
      inFlightCount = 0;
      wantedRev = 0;
      runController = new AbortController();
      load(
        current.current?._scoreOnlySeed ? (current.current.revision ?? 0) : 0,
        1,
      );
      timer = setInterval(() => load(), REFRESH_MS);
      unsubscribe = subscribeLive(id, onMessage, {
        config,
        onRefused,
        onReconnect: () => load(),
      });
    };
    const stop = () => {
      activeRun += 1;
      inFlightCount = 0;
      wantedRev = 0;
      if (runController) {
        runController.abort();
        runController = null;
      }
      clearInterval(timer);
      clearRetry();
      pending.clear();
      timer = null;
      unsubscribe();
      unsubscribe = () => {};
    };
    const onVisibility = () => (visible() ? start() : stop());
    if (visible()) start();
    if (typeof document !== "undefined")
      document.addEventListener("visibilitychange", onVisibility);
    return () => {
      live = false;
      stop();
      if (typeof document !== "undefined")
        document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [id, active, config, onlyScore, refused]);
  const data =
    active && state?.match === id && !(settling && state._scoreOnlySeed)
      ? state
      : null;
  return { data, settling: Boolean(wanted && !data && settling) };
}

/** The live state of a match while `enabled` (services/live-client.js), else null. The live
 * settings (GET /live/config) are looked at every 30 s while the match is in its window:
 * read again after a failure, after 30 s of "live off", or immediately when AppSync
 * refuses the key; without live nothing more is asked. It only listens while the tab is on
 * screen (doc "Onglet visible uniquement"): a hidden tab unsubscribes, and coming back reads
 * the full state and subscribes again. */
export default function useLiveMatch(id, enabled, options = {}) {
  return useLiveMatchState(id, enabled, options).data;
}
