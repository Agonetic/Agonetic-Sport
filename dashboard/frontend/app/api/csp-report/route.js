// The browser's reports of the report-only content security policy (security-headers.mjs):
// each one becomes a single bounded line in the function logs, "[csp] {...}". Nothing is
// stored. A body is read up to MAX_BYTES, a batch up to MAX_REPORTS, and an instance writes
// at most LOG_QUOTA lines a minute; what goes over is counted in one line, then dropped.
// Every accepted request is answered 204, so no browser retries.
import { reportHandler } from "../../../src/server/report-ingestion.js";

export const dynamic = "force-dynamic";

export const MAX_BYTES = 16 * 1024;
export const MAX_REPORTS = 10;
export const LOG_QUOTA = 20;
const TYPES = [
  "application/csp-report",
  "application/reports+json",
  "application/json",
];
const FIELD = 200;

const text = (value) =>
  typeof value === "string" ? value.slice(0, FIELD) : undefined;
// A URL keeps its origin and path; a query or a fragment may hold someone's data.
function place(value) {
  if (typeof value !== "string" || !value) return undefined;
  try {
    const url = new URL(value);
    return (
      url.origin === "null" ? url.protocol : url.origin + url.pathname
    ).slice(0, FIELD);
  } catch {
    return text(value);
  }
}
function pathOf(value) {
  try {
    return new URL(value).pathname.slice(0, FIELD);
  } catch {
    return undefined;
  }
}
const number = (value) => (Number.isFinite(value) ? value : undefined);

/** One report, in the legacy (report-uri) or the Reporting API (report-to) form. */
function entry(report) {
  const legacy = report?.["csp-report"];
  if (legacy && typeof legacy === "object")
    return {
      directive: text(
        legacy["effective-directive"] || legacy["violated-directive"],
      ),
      blocked: place(legacy["blocked-uri"]),
      page: pathOf(legacy["document-uri"]),
      source: place(legacy["source-file"]),
      line: number(legacy["line-number"]),
      column: number(legacy["column-number"]),
      disposition: text(legacy.disposition),
    };
  const body = report?.type === "csp-violation" ? report.body : null;
  if (body && typeof body === "object")
    return {
      directive: text(body.effectiveDirective),
      blocked: place(body.blockedURL),
      page: pathOf(body.documentURL || report.url),
      source: place(body.sourceFile),
      line: number(body.lineNumber),
      column: number(body.columnNumber),
      disposition: text(body.disposition),
    };
  return null;
}

const handler = reportHandler({
  types: TYPES,
  maxBytes: MAX_BYTES,
  quota: LOG_QUOTA,
  write: (line) => console.warn("[csp] " + JSON.stringify(line)),
  collect(parsed, log) {
    for (const report of (Array.isArray(parsed) ? parsed : [parsed]).slice(
      0,
      MAX_REPORTS,
    )) {
      const line = entry(report);
      if (line) log(line);
    }
  },
});

export function __resetForTests() {
  handler.reset();
}

export async function POST(request) {
  return handler.post(request);
}
