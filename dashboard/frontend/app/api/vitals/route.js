// Lightweight first-party Core Web Vitals ingestion endpoint (OPT-5F).
// Same security discipline as /api/csp-report: POST-only, strict content-type and byte ceiling,
// allowlisted metrics, stripped query strings (zero PII), fixed-window log quota, 204 response.
import { reportHandler } from "../../../src/server/report-ingestion.js";

export const dynamic = "force-dynamic";

export const MAX_BYTES = 2 * 1024;
export const LOG_QUOTA = 30;
const TYPES = ["application/json", "text/plain"];
const MAX_PATH_LEN = 120;

const METRIC_BOUNDS = Object.freeze({
  LCP: { max: 60_000, decimals: 0 },
  INP: { max: 60_000, decimals: 0 },
  FCP: { max: 60_000, decimals: 0 },
  TTFB: { max: 60_000, decimals: 0 },
  CLS: { max: 20, decimals: 3 },
});

function normalizePath(raw) {
  if (typeof raw !== "string" || !raw) return "/";
  const clean = raw.split(/[?#]/, 1)[0] || "/";
  const prefixed = clean.startsWith("/") ? clean : `/${clean}`;
  return prefixed.slice(0, MAX_PATH_LEN);
}

function sanitizeMetrics(raw) {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const out = {};
  for (const [name, spec] of Object.entries(METRIC_BOUNDS)) {
    const v = Number(raw[name]);
    if (!Number.isFinite(v) || v < 0 || v > spec.max) continue;
    const scale = 10 ** spec.decimals;
    out[name] = Math.round(v * scale) / scale;
  }
  return Object.keys(out).length ? out : null;
}

const handler = reportHandler({
  types: TYPES,
  maxBytes: MAX_BYTES,
  quota: LOG_QUOTA,
  write: (line) => console.info("[vitals] " + JSON.stringify(line)),
  collect(parsed, log) {
    const metrics = sanitizeMetrics(parsed?.metrics);
    if (metrics) {
      log({ path: normalizePath(parsed?.path), metrics });
    }
  },
});

export function __resetForTests() {
  handler.reset();
}

export async function POST(request) {
  return handler.post(request);
}
