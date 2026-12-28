import { readWithPlan } from "./plan-access.js";
import { fetchAhead } from "./reads-ahead.js";

/**
 * How many reads one page sends at once. Four was for the previous backend's capacity;
 * a club's profile queued its fifteen comparison reads behind it, four at a time. The
 * account runs ten copies of the read function at once (its quota on 11 November
 * 2026): two visitors at the same instant can be refused whatever this number is, and
 * a refused read is sent again below. Six was tried that day: a player's comparison
 * group, the longest read of his page, then waited 0.4 s for a place.
 */
export const PUBLIC_API_CONCURRENCY = 8;
export const PUBLIC_IMAGE_CONCURRENCY = 4;
const throttledResponses = new WeakMap();
const failedGroups = new WeakSet();
export const firstGroupFailure = (response) => failedGroups.has(response);
export const publicApiRetryAt = (response) => throttledResponses.get(response);
export const wasPublicApiThrottle = (response) =>
  throttledResponses.has(response);

const aborted = (signal) => {
  if (signal?.aborted)
    throw signal.reason || new DOMException("Aborted", "AbortError");
};

function delay(ms, signal) {
  aborted(signal);
  return new Promise((resolve, reject) => {
    const abort = () => {
      clearTimeout(timer);
      reject(signal.reason || new DOMException("Aborted", "AbortError"));
    };
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", abort);
      resolve();
    }, ms);
    signal?.addEventListener("abort", abort, { once: true });
  });
}

/**
 * The pauses before the line is tried again, once the connection has cut a read: some seven seconds in all, then the
 * page says that the read failed. One request is sent for all the reads that wait: an edge that refuses without a word
 * the browser may read gets five more from a page, and no read twice. Failure modes: LC-9 to LC-13,
 * docs/audits/2026-12-25/FAILURE_MODES_LOST_CONNECTION.md.
 */
export const CUT_PAUSES = [200, 500, 1000, 2000, 3000];
/** How often a read cut is sent again, each time after the line came back. */
const CUT_TRIES = 2;
/** For how long a line found down is not asked again: a page that reads at once a second time hears it at once. */
const DOWN_MS = 5000;

function retryAfter(response, now) {
  const raw = response.headers?.get?.("retry-after")?.trim();
  if (!raw) return null;
  const value = /^\d+(?:\.\d+)?$/.test(raw)
    ? Number(raw) * 1000
    : Date.parse(raw) - now;
  return Number.isFinite(value) ? Math.max(0, value) : null;
}

/** Injectable only for deterministic transport tests; callers share the instance below. */
export function createPublicApiTransport({
  concurrency = PUBLIC_API_CONCURRENCY,
  imageConcurrency = PUBLIC_IMAGE_CONCURRENCY,
  maxQueued = 256,
  now = Date.now,
  random = Math.random,
  sleep = delay,
  // A server's read answers for a page that waits: it fails at once.
  patient = typeof document !== "undefined",
} = {}) {
  if (
    !Number.isSafeInteger(concurrency) ||
    concurrency < 1 ||
    !Number.isSafeInteger(imageConcurrency) ||
    imageConcurrency < 1 ||
    imageConcurrency > concurrency ||
    !Number.isSafeInteger(maxQueued) ||
    maxQueued < 1
  )
    throw new Error("Invalid public API concurrency limit");
  let active = 0,
    images = 0,
    line = null,
    down = -DOWN_MS;
  const waiting = [];

  async function probe(input, fetcher, signal) {
    for (const pause of CUT_PAUSES) {
      // Only this pause listens for "online". Whichever wins, release the other.
      const timer = new AbortController();
      let wake;
      const early = new Promise((resolve) => {
        wake = resolve;
      });
      signal.addEventListener("abort", wake);
      globalThis.addEventListener?.("online", wake);
      try {
        await Promise.race([
          sleep(pause * (0.75 + random() / 2), timer.signal),
          early,
        ]);
      } finally {
        signal.removeEventListener("abort", wake);
        globalThis.removeEventListener?.("online", wake);
        timer.abort();
      }
      if (signal.aborted) return false;
      try {
        await fetcher(input, { method: "HEAD", signal });
        return true;
      } catch {
        if (signal.aborted) return false;
      }
    }
    down = now();
    return false;
  }

  /** One probe for all the reads that wait. Each read may leave on its own, even during a slow HEAD. */
  function reconnected(input, fetcher, signal) {
    if (now() - down < DOWN_MS) return false;
    const group = (line ??= {
      readers: new Set(),
      controller: new AbortController(),
    });
    const wait = new Promise((resolve, reject) => {
      const leave = () => {
        group.readers.delete(finish);
        resolve(false); // read() gives the caller its own abort reason.
        if (!group.readers.size) {
          line = null;
          group.controller.abort();
        }
      };
      const finish = (back, error) => {
        signal?.removeEventListener("abort", leave);
        if (error) reject(error);
        else resolve(back);
      };
      group.readers.add(finish);
      signal?.addEventListener("abort", leave, { once: true });
    });
    if (group.readers.size === 1) {
      const settle = (back, error) => {
        // A cancelled probe may finish after another page started its own.
        if (line !== group) return;
        line = null;
        for (const finish of group.readers) finish(back, error);
      };
      probe(input, fetcher, group.controller.signal).then(settle, (error) =>
        settle(false, error),
      );
    }
    return wait;
  }

  function pump() {
    while (active < concurrency && waiting.length) {
      // A crest burst must not queue interactive data behind dozens of images.
      let index = waiting.findIndex((job) => job.kind !== "image");
      if (index < 0) {
        if (images >= imageConcurrency) return;
        index = 0;
      }
      const [job] = waiting.splice(index, 1);
      job.signal?.removeEventListener("abort", job.abort);
      active++;
      if (job.kind === "image") images++;
      let released = false;
      job.resolve(() => {
        if (released) return;
        released = true;
        active--;
        if (job.kind === "image") images--;
        pump();
      });
    }
  }

  function acquire(kind, signal) {
    aborted(signal);
    if (waiting.length >= maxQueued) {
      const error = new Error(
        "Trop de lectures en attente. Réessayez dans un instant.",
      );
      error.code = "CLIENT_QUEUE_FULL";
      throw error;
    }
    return new Promise((resolve, reject) => {
      const job = { kind, signal, resolve };
      job.abort = () => {
        const index = waiting.indexOf(job);
        if (index < 0) return;
        waiting.splice(index, 1);
        reject(signal.reason || new DOMException("Aborted", "AbortError"));
      };
      signal?.addEventListener("abort", job.abort, { once: true });
      waiting.push(job);
      pump();
    });
  }

  /**
   * A read that the connection cut, before its answer or in the middle of it, is sent again. An answer, even an error,
   * is final, and so is a read that its caller gave up.
   */
  async function read(input, options = {}, fetcher = fetch, kind = "data") {
    const signal = options.signal;
    const method = String(options.method || "GET").toUpperCase();
    if (!patient || method !== "GET" || kind === "group-retry")
      return send(input, options, fetcher, kind);
    for (let tried = 0; ; tried++) {
      try {
        const response = await send(input, options, fetcher, kind);
        if (tried && kind === "group") failedGroups.delete(response);
        // Its end can be lost too: read whole here, where it can be asked again.
        return response.ok && response.body
          ? new Response(await response.arrayBuffer(), response)
          : response;
      } catch (error) {
        // The browser's word for a lost connection, in every browser.
        if (!(error instanceof TypeError) || signal?.aborted) throw error;
        const back =
          tried < CUT_TRIES && (await reconnected(input, fetcher, signal));
        aborted(signal);
        if (!back) throw Object.assign(error, { final: true });
      }
    }
  }

  async function send(input, options, fetcher, kind) {
    const signal = options.signal;
    const release = await acquire(kind, signal);
    try {
      const method = String(options.method || "GET").toUpperCase();
      const safe = method === "GET" || method === "HEAD";
      let waited = 0;
      for (let attempt = 0; ; attempt++) {
        aborted(signal);
        const response = await fetcher(input, options);
        if (signal?.aborted) {
          await response.body?.cancel().catch(() => {});
          aborted(signal);
        }
        const received = now();
        const after = retryAfter(response, received);
        const awsType = response.headers?.get?.("x-amzn-errortype") || "";
        const throttle =
          response.status === 429 ||
          (response.status === 503 &&
            (after !== null ||
              /^(?:TooManyRequestsException|ThrottlingException)(?::|$)/i.test(
                awsType,
              )));
        // Keep the receipt time even if reading the body takes seconds. A
        // throttle without a future deadline has exhausted our retry budget.
        if (throttle)
          throttledResponses.set(
            response,
            after > 0 ? received + after : Infinity,
          );
        // Only a service failure on the first attempt can be retried by a
        // group reader. Never stack it on a throttle or connection retry.
        if (
          kind === "group" &&
          !attempt &&
          response.status === 503 &&
          !throttle
        )
          failedGroups.add(response);
        if (!safe || !throttle || attempt >= 2 || kind === "group-retry")
          return response;
        const wait = Math.max(
          after || 0,
          400 * 2 ** attempt + Math.floor(random() * 150),
        );
        // Never shorten the server's requested delay to fit our retry budget.
        if (wait > 2000 || waited + wait > 4000) return response;
        await response.body?.cancel().catch(() => {});
        waited += wait;
        // Keep this permit while backing off, so a throttle does not immediately
        // unleash another queued request. Other callers retain their own signals.
        await sleep(wait, signal);
      }
    } finally {
      release();
    }
  }

  // Native images share admission with JSON reads without fetching their bytes
  // through CORS. Their owner releases this permit on load/error or cancellation.
  async function imagePermit({ signal } = {}) {
    const release = await acquire("image", signal);
    try {
      aborted(signal);
    } catch (error) {
      release();
      throw error;
    }
    const finish = () => {
      signal?.removeEventListener("abort", finish);
      release();
    };
    signal?.addEventListener("abort", finish, { once: true });
    return finish;
  }

  return {
    read,
    imagePermit,
    pending: () => ({ active, images, queued: waiting.length }),
  };
}

const publicTransport = createPublicApiTransport();
export const publicApiFetch = (input, options, fetcher = fetch, kind) =>
  readWithPlan(input, options, (sent) =>
    publicTransport.read(
      input,
      sent,
      fetcher === fetch ? fetchAhead : fetcher,
      kind,
    ),
  );
export const acquirePublicImage = (options) =>
  publicTransport.imagePermit(options);
