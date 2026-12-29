/**
 * What the page's HTML asked before the page's code was there (server/match-reads-ahead.js): the code takes those
 * answers instead of asking again. An address nobody asked early, an answer that failed or that is too old: the
 * read is made as usual.
 */
const KEEP_MS = 60_000;

/** The transport owns all rate limits, including a busy upstream without a Retry-After header. */
export function apiThrottled(response, hasDelay) {
  return (
    response.status === 429 ||
    (response.status === 503 &&
      (hasDelay ||
        /^(?:TooManyRequestsException|ThrottlingException)(?::|$)/i.test(
          response.headers?.get?.("x-amzn-errortype") || "",
        )))
  );
}

/** The answer to `input` asked by the page's HTML, once, or null. */
async function answerAhead(input, { method = "GET", signal } = {}) {
  const ahead = globalThis.window?.__vegaReadsAhead;
  const read = ahead?.reads?.[input];
  if (!read || method !== "GET" || Date.now() - ahead.at > KEEP_MS) return null;
  let leave;
  const left = new Promise((resolve) => {
    leave = () => resolve(null);
    signal?.addEventListener("abort", leave, { once: true });
  });
  const response = await Promise.race([read, left]);
  signal?.removeEventListener("abort", leave);
  // A reader that leaves leaves it for the next one; a body is read once.
  signal?.throwIfAborted();
  if (ahead.reads[input] !== read) return null;
  delete ahead.reads[input];
  // A transient failure while loading the page says nothing about availability
  // when the visitor actually needs the data. Replace this one early GET only.
  if (
    response &&
    [408, 500, 502, 503, 504].includes(response.status) &&
    !response.headers.has("retry-after") &&
    !apiThrottled(response, false)
  ) {
    await response.body?.cancel().catch(() => {});
    signal?.throwIfAborted();
    return null;
  }
  return response;
}

export async function fetchAhead(input, options) {
  return (await answerAhead(input, options)) || fetch(input, options);
}
