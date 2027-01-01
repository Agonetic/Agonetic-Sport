import { API_ORIGIN } from "../../../../src/api-origin.js";
import { RELAY_PATH, relayedOrigin } from "../../../../src/services/relay.js";

/* The relay's one read that is not passed on as it is (next.config.mjs, rewrites): it answers a redirect to an image
 * copy on the API's distribution, which the visitors of the relay cannot read (src/services/relay.js). */
export async function GET(request) {
  const upstream = await fetch(
    `${relayedOrigin}/api/assets${new URL(request.url).search}`,
    { redirect: "manual", signal: request.signal },
  ).catch(() => null);
  if (!upstream)
    return new Response(null, {
      status: 502,
      headers: { "Cache-Control": "no-store" },
    });
  const headers = {
    "Cache-Control": upstream.headers.get("cache-control") || "no-store",
  };
  const location = upstream.headers.get("location") || "";
  const origin = [API_ORIGIN, relayedOrigin].find((one) =>
    location.startsWith(`${one}/data/`),
  );
  if (upstream.status >= 300 && upstream.status < 400 && origin)
    return new Response(null, {
      status: upstream.status,
      headers: {
        ...headers,
        Location: RELAY_PATH + location.slice(origin.length),
      },
    });
  return new Response(null, {
    status: upstream.status >= 400 ? upstream.status : 404,
    headers,
  });
}
