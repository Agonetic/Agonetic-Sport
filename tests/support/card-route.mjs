import * as cardsServer from "../../dashboard/frontend/src/i18n/cards-server.js";

/** Record what the route would draw, retaining its real language and cache headers. */
export function cardRouteStubs(src, record) {
  class ImageResponse extends Response {
    constructor(element, options = {}) {
      super("PNG", { status: 200, headers: { "content-type": "image/png", ...options.headers } });
      record(element, options);
    }
  }
  return {
    "next/og": { ImageResponse },
    [`${src}/server/card-fonts.js`]: { createCardFontLoader: () => async () => [] },
    [`${src}/server/safe-card-image.js`]: { fetchCardImageDataUrl: async () => null },
    [`${src}/i18n/cards-server.js`]: cardsServer,
  };
}
