import { after } from "node:test";
import http from "node:http";
import { context } from "./context.mjs";
import { createHandler } from "../src/handler.mjs";

const servers = [];
after(() => Promise.all(servers.map((s) => new Promise((done) => s.close(done)))));

export const json = (status, value, headers = {}) =>
  new Response(JSON.stringify(value), { status, headers: { "content-type": "application/json; charset=utf-8", ...headers } });

// A local origin: `answer(url, real)` first (real: the seed's handler, its release VEGA_RELEASE; a 404 without the
// seed), else the handler. `seen`: every request, in order.
export async function origin(answer = () => null) {
  const handle = context.reader ? createHandler({ read: context.reader.read, clock: () => context.now }) : null;
  const seen = [];
  const server = http.createServer(async (req, res) => {
    const url = new URL(req.url, "http://local");
    seen.push(url);
    const real = () => (handle ? handle(new Request(url, { method: req.method, headers: req.headers }))
      : json(404, { ok: false, error: { code: "RESOURCE_NOT_FOUND", retry: false } }));
    const response = (await answer(url, real)) || (await real());
    res.writeHead(response.status, Object.fromEntries(response.headers));
    res.end(Buffer.from(await response.arrayBuffer()));
  });
  await new Promise((done) => server.listen(0, "127.0.0.1", done));
  servers.push(server);
  return Object.assign(`http://127.0.0.1:${server.address().port}`, { seen });
}
