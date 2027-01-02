export const BASE_HEADERS = {
  "content-type": "application/json; charset=utf-8",
  "cache-control": "no-store",
  "x-content-type-options": "nosniff",
};

export function jsonFailure(status, headers, error, extra) {
  return new Response(
    JSON.stringify({
      ok: false,
      ...extra,
      error,
    }),
    {
      status,
      headers: { ...BASE_HEADERS, ...headers },
    },
  );
}

/**
 * The origin the browser addressed: Host (X-Forwarded-Host behind Vercel's proxy) and the protocol, else the URL's.
 * `next start` builds request.url on localhost whatever the Host; a browser cannot forge the Host of its requests.
 */
export function ownOrigin(request, url) {
  const host = (
    request.headers.get("x-forwarded-host") ??
    request.headers.get("host") ??
    ""
  )
    .split(",")[0]
    .trim();
  if (!host) return url.origin;
  const proto = (
    request.headers.get("x-forwarded-proto") ?? url.protocol.replace(/:$/, "")
  )
    .split(",")[0]
    .trim();
  try {
    return new URL(`${proto}://${host}`).origin;
  } catch {
    return url.origin;
  }
}
