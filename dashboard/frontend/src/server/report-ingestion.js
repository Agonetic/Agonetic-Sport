const WINDOW_MS = 60 * 1000;

const empty = (status) =>
  new Response(null, { status, headers: { "Cache-Control": "no-store" } });

async function readBounded(request, maxBytes) {
  const declared = Number(request.headers.get("content-length"));
  if (Number.isFinite(declared) && declared > maxBytes) return null;
  const reader = request.body?.getReader();
  if (!reader) return "";
  const chunks = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > maxBytes) {
      await reader.cancel();
      return null;
    }
    chunks.push(value);
  }
  return new TextDecoder().decode(Buffer.concat(chunks));
}

/** Give each endpoint its own logging window, even if they run in the same process. */
export function reportHandler({ types, maxBytes, quota, write, collect }) {
  let windowStart = 0;
  let logged = 0;
  let dropped = 0;

  function reset() {
    windowStart = 0;
    logged = 0;
    dropped = 0;
  }

  function log(line) {
    const now = Date.now();
    if (now - windowStart >= WINDOW_MS) {
      if (dropped) write({ dropped });
      windowStart = now;
      logged = 0;
      dropped = 0;
    }
    if (logged < quota) {
      logged++;
      write(line);
    } else dropped++;
  }

  async function post(request) {
    const type = (request.headers.get("content-type") || "")
      .split(";")[0]
      .trim()
      .toLowerCase();
    if (!types.includes(type)) return empty(415);
    const body = await readBounded(request, maxBytes);
    if (body === null) return empty(413);
    let parsed;
    try {
      parsed = JSON.parse(body);
    } catch {
      return empty(400);
    }
    collect(parsed, log);
    return empty(204);
  }

  return { post, reset };
}
