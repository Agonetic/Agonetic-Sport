// Ultra-lightweight registry for route-only UI message packs (account, auth, onboarding, fantasy; OPT-5B).
// Fetches /i18n/extra/<lang>.json in the browser (0 bytes in client JS chunks for non-FR locales),
// mirroring details-registry.js, while keeping Node ESM test compatibility.
import { packRegistry } from "./text-file.js";
import { loadExtraPack } from "./messages-loader.js";

export const {
  subscribe: subscribeExtra,
  has: hasExtraConsumer,
  register: registerFallbackExtra,
  get: getCachedExtra,
  seed: seedExtraMessages,
  load: loadExtraMessages,
  mark: markExtraConsumer,
} = packRegistry(loadExtraPack);
