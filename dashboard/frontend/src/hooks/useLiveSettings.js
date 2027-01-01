"use client";
import { useCallback, useEffect, useRef } from "react";
import {
  forgetLiveConfig,
  liveConfigured,
  loadLiveConfig,
  peekLiveConfig,
} from "../services/live-client.js";

export const REFRESH_MS = 30_000;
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
