"use client";
// Zero-dependency native Core Web Vitals reporter (OPT-5F).
// Samples 10% of sessions, observes LCP, CLS, INP, FCP, and TTFB via PerformanceObserver,
// and flushes one compact same-origin beacon to /api/vitals on page hide.
import { useEffect } from "react";

export const VITALS_SAMPLE_RATE = 0.1;

export default function WebVitalsReporter() {
  useEffect(() => {
    if (
      typeof window === "undefined" ||
      typeof PerformanceObserver !== "function" ||
      typeof navigator === "undefined" ||
      typeof navigator.sendBeacon !== "function"
    ) {
      return undefined;
    }
    if (Math.random() >= VITALS_SAMPLE_RATE) {
      return undefined;
    }

    const initialPath = window.location.pathname || "/";
    const metrics = {};
    const observers = new Map();
    const interactions = new Map();
    let firstShift, lastShift;
    let burst = 0;
    let worst = 0;
    let flushed = false;

    try {
      const nav = performance.getEntriesByType?.("navigation")?.[0];
      if (nav && Number.isFinite(nav.responseStart) && nav.responseStart >= 0) {
        metrics.TTFB = Math.round(nav.responseStart);
      }
    } catch {}

    const observe = (type, onEntries, extra = {}) => {
      try {
        const obs = new PerformanceObserver((list) =>
          onEntries(list.getEntries()),
        );
        obs.observe({ type, buffered: true, ...extra });
        observers.set(obs, onEntries);
      } catch {}
    };

    observe("largest-contentful-paint", (entries) => {
      const last = entries.at(-1);
      if (last && Number.isFinite(last.startTime))
        metrics.LCP = Math.round(last.startTime);
    });
    observe("paint", (entries) => {
      for (const entry of entries) {
        if (
          entry.name === "first-contentful-paint" &&
          Number.isFinite(entry.startTime)
        ) {
          metrics.FCP = Math.round(entry.startTime);
        }
      }
    });
    observe("layout-shift", (entries) => {
      for (const { hadRecentInput, startTime, value } of entries) {
        if (hadRecentInput || !Number.isFinite(value)) continue;
        if (
          firstShift === undefined ||
          startTime - lastShift >= 1000 ||
          startTime - firstShift >= 5000
        ) {
          firstShift = startTime;
          burst = 0;
        }
        lastShift = startTime;
        burst += value;
        worst = Math.max(worst, burst);
      }
      metrics.CLS = Math.round(worst * 1000) / 1000;
    });
    observe(
      "event",
      (entries) => {
        for (const { interactionId, duration } of entries) {
          if (
            interactionId &&
            Number.isFinite(duration) &&
            duration > (interactions.get(interactionId) ?? 0)
          )
            interactions.set(interactionId, duration);
        }
      },
      { durationThreshold: 16 },
    );

    const flush = () => {
      if (flushed) return;
      flushed = true;
      for (const [obs, add] of observers) {
        const pending = obs.takeRecords();
        if (pending.length) add(pending);
        obs.disconnect();
      }
      observers.clear();
      if (interactions.size) {
        // The native count includes interactions faster than the observer threshold.
        const count = Math.max(
          performance.interactionCount ?? 0,
          interactions.size,
        );
        const times = [...interactions.values()].sort((a, b) => b - a);
        const value = times[Math.floor(count / 50)];
        if (value !== undefined) metrics.INP = Math.round(value);
        interactions.clear();
      }
      if (!Object.keys(metrics).length) return;
      try {
        const payload = JSON.stringify({ path: initialPath, metrics });
        navigator.sendBeacon(
          "/api/vitals",
          new Blob([payload], { type: "application/json" }),
        );
      } catch {}
    };

    const onVisibility = () => {
      if (document.visibilityState === "hidden") flush();
    };
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("pagehide", flush);

    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("pagehide", flush);
      for (const obs of observers.keys()) {
        try {
          obs.disconnect();
        } catch {}
      }
    };
  }, []);

  return null;
}
