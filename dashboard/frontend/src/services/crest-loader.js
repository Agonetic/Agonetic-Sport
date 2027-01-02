/* Direct CloudFront CORS crest pixel loader with Chrome non-CORS warm-cache recovery
 * and same-origin /api/crest/[...path] fallback (docs/audits/2026-12-01/perf-wave2-frontend-failure-modes.md). */
import { safeResolvedMedia } from "./resolved-media.js";
import { crestColours } from "./crest-colours.js";
export { clubColour, matchColours } from "./crest-colours.js";

const SIDE = 48;
const MAX_CACHE_ENTRIES = 256;
const read = new Map();

/**
 * Validated CloudFront `/data/sources/...` crest target and its same-origin fallback path,
 * or null if the URL is not a safe resolved media copy.
 */
export function crestTarget(resolved) {
  const direct = safeResolvedMedia(resolved);
  if (!direct) return null;
  return {
    direct,
    fallback: "/api/crest" + new URL(direct).pathname,
  };
}

function extractCanvasColours(source, width, height, documentImpl) {
  if (!width || !height || !documentImpl) return { ok: false };
  try {
    // Sampling the palette should not stall the page's rendering surface.
    const options = { willReadFrequently: true };
    let context;
    try {
      if (globalThis.OffscreenCanvas)
        context = new OffscreenCanvas(SIDE, SIDE).getContext("2d", options);
    } catch {
      // Some engines expose the constructor without 2D support.
    }
    if (!context) {
      const canvas = documentImpl.createElement("canvas");
      canvas.width = canvas.height = SIDE;
      context = canvas.getContext("2d", options);
    }
    if (!context) return { ok: false };
    const scale = Math.min(SIDE / width, SIDE / height) || 1;
    const w = width * scale;
    const h = height * scale;
    context.drawImage(source, (SIDE - w) / 2, (SIDE - h) / 2, w, h);
    return {
      ok: true,
      colours: crestColours(context.getImageData(0, 0, SIDE, SIDE).data),
    };
  } catch {
    return { ok: false };
  }
}

function loadImageColours(
  src,
  { crossOrigin = null, ImageImpl, documentImpl },
) {
  if (!src || typeof ImageImpl !== "function")
    return Promise.resolve({ ok: false });
  return new Promise((resolve) => {
    const image = new ImageImpl();
    // crossOrigin MUST be assigned before src so the browser sends an Origin header on the fetch.
    if (crossOrigin) {
      image.crossOrigin = crossOrigin;
      image.referrerPolicy = "no-referrer";
    }
    image.decoding = "async";
    image.onload = () =>
      resolve(
        extractCanvasColours(
          image,
          image.naturalWidth,
          image.naturalHeight,
          documentImpl,
        ),
      );
    image.onerror = () => resolve({ ok: false });
    image.src = src;
  });
}

async function fetchCorsColours(
  address,
  { fetchImpl, createImageBitmapImpl, URLImpl, ImageImpl, documentImpl },
) {
  if (typeof fetchImpl !== "function") return { ok: false };
  try {
    // Bypass any stale pre-CORS or non-CORS HTTP disk cache entry and refresh it with ACAO: *.
    const response = await fetchImpl(address, {
      mode: "cors",
      credentials: "omit",
      cache: "reload",
      referrerPolicy: "no-referrer",
    });
    if (!response?.ok) return { ok: false };
    const blob = await response.blob();
    if (typeof createImageBitmapImpl === "function") {
      try {
        const bitmap = await createImageBitmapImpl(blob);
        try {
          const readBitmap = extractCanvasColours(
            bitmap,
            bitmap.width,
            bitmap.height,
            documentImpl,
          );
          if (readBitmap.ok) return readBitmap;
        } finally {
          bitmap?.close?.();
        }
      } catch {
        // Fall through to object URL decoding if createImageBitmap rejects the format.
      }
    }
    if (typeof URLImpl?.createObjectURL === "function") {
      const objectUrl = URLImpl.createObjectURL(blob);
      try {
        return await loadImageColours(objectUrl, { ImageImpl, documentImpl });
      } finally {
        URLImpl.revokeObjectURL?.(objectUrl);
      }
    }
    return { ok: false };
  } catch {
    return { ok: false };
  }
}

/**
 * Loads dominant colours for a validated CloudFront crest URL:
 *  1. Direct CloudFront CORS Image (`crossOrigin = "anonymous"`, 0 serverless hops).
 *  2. Single cache-safe CORS fetch retry (`cache: "reload"`) on `onerror` or canvas `SecurityError`.
 *  3. Same-origin `/api/crest/...` fallback so crests never break even behind CORS-stripping proxies.
 */
export function loadCrestColours(resolved, options = {}) {
  return loadTarget(crestTarget(resolved), options);
}

async function loadTarget(
  target,
  {
    ImageImpl = globalThis.Image,
    documentImpl = globalThis.document,
    fetchImpl = globalThis.fetch,
    createImageBitmapImpl = globalThis.createImageBitmap,
    URLImpl = globalThis.URL,
  } = {},
) {
  if (!target) return [];

  // If the score has already painted, read its own decoded pixels. A
  // second Image's load event can otherwise block on a busy drawing surface.
  const marks = documentImpl?.querySelectorAll?.(
    `img[src="${target.fallback}"]`,
  );
  if (marks?.length) {
    const ready = Array.from(marks).find(
      (img) =>
        img.complete &&
        img.naturalWidth &&
        (img.currentSrc === img.src || img.currentSrc === target.direct),
    );
    const mark = ready || marks[0];
    const source = mark.previousElementSibling;
    const wide =
      source?.srcset === target.direct &&
      globalThis.matchMedia?.(source.media).matches;
    if (!ready) {
      // Wait for the image already loading instead of requesting it twice.
      let timer;
      try {
        await Promise.race([
          mark.decode(),
          new Promise((resolve) => {
            timer = setTimeout(resolve, 2200);
          }),
        ]);
      } catch {
        // The image may already have been replaced by the retry.
      } finally {
        clearTimeout(timer);
      }
    }
    if (mark.complete && mark.naturalWidth) {
      const sampled = extractCanvasColours(
        mark,
        mark.naturalWidth,
        mark.naturalHeight,
        documentImpl,
      );
      if (sampled.ok) return sampled.colours;
    }
    if (wide) {
      const other = await loadImageColours(target.fallback, {
        crossOrigin: "anonymous",
        ImageImpl,
        documentImpl,
      });
      return other.ok ? other.colours : [];
    }
  }

  const direct = await loadImageColours(target.direct, {
    crossOrigin: "anonymous",
    ImageImpl,
    documentImpl,
  });
  if (direct.ok) return direct.colours;

  const retried = await fetchCorsColours(target.direct, {
    fetchImpl,
    createImageBitmapImpl,
    URLImpl,
    ImageImpl,
    documentImpl,
  });
  if (retried.ok) return retried.colours;

  const proxied = await loadImageColours(target.fallback, {
    ImageImpl,
    documentImpl,
  });
  return proxied.ok ? proxied.colours : [];
}

/** Deduplicated, bounded per-page-load crest colour reader keyed by validated CloudFront URL. */
export function cachedCrestColours(resolved) {
  const target = crestTarget(resolved);
  if (!target) return Promise.resolve([]);
  const key = target.direct;
  if (read.has(key)) {
    const existing = read.get(key);
    read.delete(key);
    read.set(key, existing);
    return existing;
  }
  while (read.size >= MAX_CACHE_ENTRIES) {
    const oldest = read.keys().next().value;
    read.delete(oldest);
  }
  const promise = loadTarget(target);
  read.set(key, promise);
  return promise;
}
