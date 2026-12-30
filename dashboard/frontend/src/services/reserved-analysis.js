/**
 * A reserved analysis, worked out by the site's own server for the plans that open it (server/reserved-analyses.js).
 * `question` null: not asked. Its answer is null when the plan does not open it or the server cannot say.
 */
import { useMemo } from "react";
import { useResource } from "./resources.js";
import { compactRankings, RANKINGS } from "./similar-rankings.js";
import { packPercentiles, PERCENTILES } from "./similar-upload.js";

// Frozen response from the JSON-only site when it refused application/gzip before reading.
const OLD_MEDIA_REFUSAL =
  '{"ok":false,"error":{"code":"INVALID_REQUEST","message":"Requête invalide."}}';
let jsonOnlyUntil = 0;

/** A short name for a question, so the same one is not asked twice (FNV-1a, 53 bits). */
function nameOf(text) {
  let a = 0x811c9dc5,
    b = 0x1000193;
  for (let i = 0; i < text.length; i++) {
    const c = text.charCodeAt(i);
    a = Math.imul(a ^ c, 0x01000193);
    b = Math.imul(b ^ c, 0x5bd1e995);
  }
  return `${(a >>> 0).toString(36)}${(b >>> 0).toString(36)}${text.length}`;
}

// Yield between bounded views of the upload so a phone can still handle input.
function uploadChunks(source) {
  let offset = 0;
  return new ReadableStream({
    async pull(controller) {
      if (offset)
        await (globalThis.scheduler?.yield?.() ??
          new Promise((resolve) => setTimeout(resolve, 0)));
      const end = offset + 48 * 1024;
      controller.enqueue(source.subarray(offset, end));
      offset = end;
      if (end >= source.length) controller.close();
    },
  });
}

// Some browsers can cancel fetch but lack AbortSignal.throwIfAborted().
function checkCancelled(signal) {
  if (signal?.aborted)
    throw signal.reason ?? new DOMException("Aborted", "AbortError");
}

/** A whole position can cost several seconds of upload. Keep the question and its cache key as JSON. */
async function compress(body, signal, question) {
  checkCancelled(signal);
  try {
    // Each UTF-16 code unit accounts for one to three UTF-8 bytes.
    // Only measure the original (including whitespace) when the byte limit
    // or the smaller representation cannot be decided from those bounds.
    let bytesOfBody;
    const raw = () => (bytesOfBody ??= new TextEncoder().encode(body));
    const limit = 2 * 1024 * 1024;
    const fits = 3 * body.length <= limit || raw().length <= limit;
    if (fits) question ??= JSON.parse(body);
    const packed = fits && packPercentiles(question);
    const source =
      packed && (packed.length < body.length || packed.length < raw().length)
        ? packed
        : raw();
    const stream = uploadChunks(source).pipeThrough(
      new CompressionStream("gzip"),
      { signal },
    );
    const bytes = await new Response(stream).arrayBuffer();
    if (bytes.byteLength && bytes.byteLength < source.length)
      return {
        type: source === packed ? PERCENTILES : "application/gzip",
        bytes,
        metrics: source === packed ? question.keys.length : undefined,
      };
  } catch {
    // An unavailable encoder costs no request. A cancelled read must not start one.
    checkCancelled(signal);
  }
}

// The page already has the rows that produced the JSON cache key. Standalone
// callers can still send just the serialized question.
export async function askAnalysis(kind, body, signal, question) {
  const post = (gzip) => {
    checkCancelled(signal);
    return fetch(`/api/analyses/${kind}`, {
      method: "POST",
      headers: {
        "content-type": gzip?.type ?? "application/json",
        ...(gzip?.type === PERCENTILES &&
          Uint8Array.fromBase64 && { accept: RANKINGS }),
      },
      body: gzip?.bytes ?? body,
      cache: "no-store",
      signal,
    });
  };
  const gzip =
    kind === "similar-profiles" &&
    body.length >= 128 * 1024 &&
    performance.now() >= jsonOnlyUntil &&
    typeof CompressionStream === "function"
      ? await compress(body, signal, question)
      : undefined;
  let response = await post(gzip);
  // During a rollback, resend only on that exact refusal. A newer error or a wait must stand.
  const retryAsJson =
    gzip &&
    !response.redirected &&
    response.status === 400 &&
    !response.headers.has("retry-after") &&
    /^application\/json\s*(;|$)/i.test(response.headers.get("content-type")) &&
    (await response.text().catch(() => null)) === OLD_MEDIA_REFUSAL;
  if (retryAsJson) response = await post();
  if (!response.ok) {
    const error = new Error(`Analyse indisponible (HTTP ${response.status})`);
    error.status = response.status;
    throw error;
  }
  const { data } = await response.json();
  // Only a successful resend confirms the rollback. Spare the next player a
  // double upload in this tab, then give a newer server another chance.
  if (retryAsJson) jsonOnlyUntil = performance.now() + 60_000;
  return kind === "similar-profiles"
    ? compactRankings(data, gzip?.metrics)
    : data;
}

export function useReservedAnalysis(kind, question) {
  // Both callers keep the same question while the visitor explores its answer.
  const body = useMemo(
    () => (question ? JSON.stringify(question) : ""),
    [question],
  );
  const name = useMemo(() => nameOf(body), [body]);
  return useResource(
    `analysis:${kind}:${name}`,
    ({ signal } = {}) => askAnalysis(kind, body, signal, question),
    Boolean(body),
  );
}
