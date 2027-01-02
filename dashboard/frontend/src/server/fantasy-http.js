const HEADERS = {
  "content-type": "application/json; charset=utf-8",
  "cache-control": "no-store",
  "x-content-type-options": "nosniff",
};

/** Only a successful market listing is shared by the browser. */
export function fantasyReply(body, { fallback = 400, cache } = {}) {
  return new Response(JSON.stringify(body), {
    status: body.ok ? 200 : body.status || fallback,
    headers:
      body.ok && cache ? { ...HEADERS, "cache-control": cache } : HEADERS,
  });
}

/** Read the roster or a team identifier, under the size limit for that route. */
export async function fantasyPost(request, maxBytes, run) {
  const ct = request.headers.get("content-type") || "";
  if (!/^application\/json\b/i.test(ct)) {
    return fantasyReply(
      {
        ok: false,
        code: "UNSUPPORTED_MEDIA_TYPE",
        message: "JSON body expected.",
      },
      { fallback: 415 },
    );
  }
  const bytes = new Uint8Array(await request.arrayBuffer());
  if (bytes.length > maxBytes) {
    return fantasyReply(
      { ok: false, code: "BODY_TOO_LARGE", message: "Payload too large." },
      { fallback: 413 },
    );
  }
  let body;
  try {
    body = JSON.parse(new TextDecoder().decode(bytes));
  } catch {
    return fantasyReply(
      { ok: false, code: "INVALID_JSON", message: "Invalid JSON." },
      { fallback: 400 },
    );
  }
  return fantasyReply(await run(body));
}
