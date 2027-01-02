/** A slow reader. Keep the original URL when testing the transport, but record browser requests as strings. */
export function pendingFetcher({ urlOf = (url) => url, abortReason = (signal) => signal.reason } = {}) {
  const started = [];
  const fetcher = (url, { signal } = {}) =>
    new Promise((resolve, reject) => {
      started.push({ url: urlOf(url), signal, resolve, reject, finish: () => resolve(new Response("ok")) });
      signal?.addEventListener("abort", () => reject(abortReason(signal)), { once: true });
    });
  return { fetcher, started };
}

export function pendingFetch(t, abortReason) {
  const { fetcher, started } = pendingFetcher({ urlOf: String, abortReason });
  t.mock.method(globalThis, "fetch", fetcher);
  return started;
}

/** A retry starts a new promise. Expose only the latest request to the test. */
export function pendingLoad() {
  const request = { calls: 0 };
  request.load = ({ signal }) => {
    request.calls++;
    Object.assign(request, Promise.withResolvers(), { signal });
    return request.promise;
  };
  return request;
}
