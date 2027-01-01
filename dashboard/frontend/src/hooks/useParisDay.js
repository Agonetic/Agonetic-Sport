"use client";
import { useEffect, useReducer } from "react";
import { parisDay } from "../services/fixtures.js";
import { useStaticTime } from "./useStaticRender.js";

export function nextParisMidnightMs(now) {
  const cur = parisDay(now);
  let lo = now;
  let hi = now + 26 * 3_600_000;
  while (parisDay(hi) === cur) hi += 3_600_000;
  while (hi - lo > 1000) {
    const mid = Math.floor((lo + hi) / 2);
    if (parisDay(mid) === cur) lo = mid;
    else hi = mid;
  }
  return hi + 1000;
}

export function useParisDay() {
  const today = parisDay(useStaticTime(Date.now()));
  const [, wake] = useReducer((value) => value + 1, 0);
  useEffect(() => {
    const now = Date.now();
    if (parisDay(now) !== today) {
      wake();
      return;
    }
    const timer = setTimeout(wake, nextParisMidnightMs(now) - now);
    return () => clearTimeout(timer);
  }, [today]);
  return today;
}
