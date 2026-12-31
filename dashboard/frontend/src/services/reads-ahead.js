import { askMatchPage, PAGE_TIMEOUT_MS } from "./match-page-reads.js";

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

/** What `read` gives, unless the reader leaves: it then leaves it for the next one. */
async function waited(read, signal) {
  signal?.throwIfAborted();
  let leave;
  const left = new Promise((resolve) => {
    leave = () => resolve(null);
    signal?.addEventListener("abort", leave, { once: true });
  });
  const answer = await Promise.race([read, left]);
  signal?.removeEventListener("abort", leave);
  return answer;
}

/** The answer to `input` asked by the page's HTML, once, or null. */
async function answerAhead(input, { method = "GET", signal } = {}) {
  const ahead = globalThis.window?.__vegaReadsAhead;
  const read = ahead?.reads?.[input];
  if (!read || method !== "GET" || Date.now() - ahead.at > KEEP_MS) return null;
  const response = await waited(read, signal);
  signal?.throwIfAborted();
  // A body is read once.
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

/** The answer to `input` in the one answer of the page (match-page-reads.js, player-page-reads.js), once, or null. */
async function partOfPage(
  input,
  { method = "GET", signal, pageGeneration } = {},
) {
  const page = globalThis.window?.__vegaMatchPage;
  // A new season read can start before the player's blocks render again.
  if (pageGeneration && page?.generation && pageGeneration !== page.generation)
    return null;
  // An address made from an earlier part has a part when its turn comes to be known.
  const more = method === "GET" && page?.more?.exec(input)?.[0];
  const part = more || (method === "GET" && page?.left?.get(input));
  if (!part) return null;
  signal?.throwIfAborted();
  // Readers already waiting share even an answer with max-age=0.
  const started = Date.now();
  if (
    page.received &&
    (started < page.received.at || started >= page.received.until)
  )
    return null;
  page.answer ||= askMatchPage(page.url, PAGE_TIMEOUT_MS);
  const answer = await waited(page.answer, signal);
  signal?.throwIfAborted();
  if (page !== globalThis.window?.__vegaMatchPage) return null;
  page.received = answer;
  const held = (page.left.delete(input) || more) && answer?.parts?.[part];
  if (!held || started > answer.until) return null;
  // Once: whoever asks again wants the answer of now.
  delete answer.parts[part];
  return Response.json(held.body, { status: held.status });
}

export async function fetchAhead(input, options) {
  const answer =
    (await answerAhead(input, options)) || (await partOfPage(input, options));
  if (answer) return answer;
  options?.signal?.throwIfAborted();
  return fetch(input, options);
}
