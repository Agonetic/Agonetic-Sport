import { createHash } from "node:crypto";
import { API_ORIGIN } from "../../../../src/api-origin.js";
import { safeResolvedMedia } from "../../../../src/services/resolved-media.js";

import {
  MAX_IMAGE_BYTES,
  readCapped,
} from "../../../../src/server/safe-card-image.js";

// The featured teams can share the document connection with the match and
// the colour sampler. Other charts can use this route if direct CORS fails.
const TYPES = {
  webp: "image/webp",
  png: "image/png",
  jpg: "image/jpeg",
  jpeg: "image/jpeg",
};

// At most 2 MiB of verified public originals per process, shared across
// languages. A miss does not prevent the browser retrying the direct copy.
const small = new Map();
async function readCopy(address, signal, digest) {
  const cached = small.get(address);
  if (cached) return cached;
  const upstream = await fetch(address, {
    signal: AbortSignal.any([signal, AbortSignal.timeout(1800)]),
    redirect: "error",
    cache: "no-store",
  });
  if (!upstream.ok) {
    await upstream.body?.cancel();
    return null;
  }
  const bytes = await readCapped(upstream, MAX_IMAGE_BYTES);
  if (!bytes?.length) return null;
  if (digest) {
    if (createHash("sha256").update(bytes).digest("hex") !== digest)
      return null;
    if (bytes.length <= 32 * 1024) {
      if (small.size >= 64) small.delete(small.keys().next().value);
      small.set(address, bytes);
    }
  }
  return bytes;
}

export async function GET(request, { params }) {
  const { path } = await params;
  const address = safeResolvedMedia(`${API_ORIGIN}/${(path || []).join("/")}`);
  const digest = address.match(
    /\/data\/sources\/v2\/images\/([0-9a-f]{64})\.[a-z]+$/,
  )?.[1];
  const bytes =
    address &&
    (await readCopy(address, request.signal, digest).catch(() => null));
  if (!bytes)
    return new Response(null, {
      status: 404,
      headers: { "Cache-Control": "no-store" },
    });
  return new Response(bytes, {
    headers: {
      "Content-Type": TYPES[address.split(".").pop()],
      "Cache-Control": digest
        ? "public, max-age=31536000, immutable"
        : "no-store",
      "X-Content-Type-Options": "nosniff",
    },
  });
}
