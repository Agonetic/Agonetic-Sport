// One GET, the network (no answer, a reset, 20 s without an answer) tried once more: its status, time, headers and JSON
// (undefined when the body is not JSON), or the network's error code.
export async function get(base, path) {
  for (let attempt = 1; ; attempt++) {
    const started = performance.now();
    try {
      const response = await fetch(base + path, { headers: { accept: "application/json" }, signal: AbortSignal.timeout(20_000) });
      const text = await response.text();
      let json;
      try {
        json = JSON.parse(text);
      } catch {
        json = undefined;
      }
      return { status: response.status, ms: Math.round(performance.now() - started), headers: response.headers, json };
    } catch (error) {
      if (attempt >= 2) return { network: String(error?.cause?.code || error?.name || "error").slice(0, 40) };
    }
  }
}
