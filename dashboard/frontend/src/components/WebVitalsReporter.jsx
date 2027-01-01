"use client";
import { useEffect } from "react";

export const VITALS_SAMPLE_RATE = 0.1;

function sampleVitals(load = () => import("../services/web-vitals.js")) {
  if (
    typeof window === "undefined" ||
    typeof PerformanceObserver !== "function" ||
    typeof navigator === "undefined" ||
    typeof navigator.sendBeacon !== "function" ||
    Math.random() >= VITALS_SAMPLE_RATE
  )
    return;

  const path = window.location.pathname || "/";
  let disposed = false;
  let monitor;
  let hidden = false;
  const flush = () => {
    hidden = true;
    monitor?.flush();
  };
  const onVisibility = () => {
    if (document.visibilityState === "hidden") flush();
  };
  document.addEventListener("visibilitychange", onVisibility);
  window.addEventListener("pagehide", flush);
  load()
    .then(({ watchVitals }) => {
      if (disposed) return;
      monitor = watchVitals((metrics) => {
        try {
          navigator.sendBeacon(
            "/api/vitals",
            new Blob([JSON.stringify({ path, metrics })], {
              type: "application/json",
            }),
          );
        } catch {}
      });
      if (hidden) flush();
      else onVisibility();
    })
    .catch(() => {});
  return () => {
    disposed = true;
    document.removeEventListener("visibilitychange", onVisibility);
    window.removeEventListener("pagehide", flush);
    monitor?.stop();
  };
}

export default function WebVitalsReporter() {
  useEffect(sampleVitals, []);
  return null;
}
