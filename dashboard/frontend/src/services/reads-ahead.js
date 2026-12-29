/**
 * What the page's HTML asked before the page's code was there (server/match-reads-ahead.js): the code takes those
 * answers instead of asking again. An address nobody asked early, an answer that failed or that is too old: the
 * read is made as usual.
 */
const KEEP_MS = 60_000;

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
  return response;
}

export async function fetchAhead(input, options) {
  return (await answerAhead(input, options)) || fetch(input, options);
}
