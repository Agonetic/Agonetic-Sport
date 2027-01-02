"use client";
import { useCallback, useEffect, useRef } from "react";
import {
  forgetLiveConfig,
  liveConfigured,
  loadLiveConfig,
  peekLiveConfig,
} from "../services/live-client.js";

export const REFRESH_MS = 30_000;
/** An active list ticks until its scores no longer need a live read. */
export function tickLiveClock(setNow) {
  const id = window.setInterval(() => setNow(Date.now()), REFRESH_MS);
  return () => window.clearInterval(id);
}

/** An idle list may already be live after sleep. Otherwise wake half an hour before
 * the next eligible kickoff, checking again in an hour for later matches. */
export function wakeForKickoff(matches, now, setNow, liveAt, kickoff) {
  const current = Math.max(now, Date.now());
  if (matches.some((match) => liveAt(match, current))) {
    setNow(current);
    return;
  }
  let next = Infinity;
  for (const match of matches) {
    const open = Date.parse(kickoff(match) || "") - 30 * 60_000;
    if (open > current && open < next) next = open;
  }
  if (!Number.isFinite(next)) return;
  const delay = Math.min(3_600_000, Math.max(1_000, next - current));
  const timer = window.setTimeout(() => setNow(Date.now()), delay);
  return () => window.clearTimeout(timer);
}

export const visible = () =>
  typeof document === "undefined" || document.visibilityState !== "hidden";

export const initialSettings = (wanted) =>
  wanted && typeof peekLiveConfig === "function" ? peekLiveConfig() : null;

/** Refresh until this reader stops watching. Refusals belong to its own
 * subscription, even if another reader shares the transport. */
export function useLiveSettings(enabled, setConfig, setSettling) {
  const refresh = useRef(null);
  const refused = useRef(null);
  useEffect(() => {
    if (!enabled) {
      setSettling?.(false);
      return;
    }
    let live = true,
      checkSeq = 0;
    const check = () => {
      const seq = ++checkSeq;
      if (refused.current) forgetLiveConfig(refused.current);
      return loadLiveConfig().then((settings) => {
        if (!live || seq !== checkSeq) return settings;
        const sig = settings ? JSON.stringify(settings) : null;
        if (
          refused.current &&
          (!liveConfigured(settings) || JSON.stringify(refused.current) !== sig)
        ) {
          refused.current = null;
        }
        setConfig((old) => (JSON.stringify(old) === sig ? old : settings));
        if (!liveConfigured(settings)) setSettling?.(false);
        return settings;
      });
    };
    refresh.current = check;
    // A hidden tab does not ask (RD-3); it does as soon as it is seen again, if it missed a turn.
    let missed = !visible();
    if (!missed) check();
    const timer = setInterval(() => {
      if (visible()) check();
      else missed = true;
    }, REFRESH_MS);
    const onSeen = () => {
      if (!missed || !visible()) return;
      missed = false;
      check();
    };
    if (typeof document !== "undefined")
      document.addEventListener("visibilitychange", onSeen);
    return () => {
      live = false;
      refresh.current = null;
      refused.current = null;
      clearInterval(timer);
      if (typeof document !== "undefined")
        document.removeEventListener("visibilitychange", onSeen);
    };
  }, [enabled, setConfig, setSettling]);
  return useCallback((config) => {
    refused.current = config;
    if (refresh.current) refresh.current();
    else forgetLiveConfig(config);
  }, []);
}
