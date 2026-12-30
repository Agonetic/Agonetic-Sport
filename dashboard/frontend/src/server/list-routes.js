// What the routes of the reserved lists share (app/api/finds, app/api/styles): who may read them, and how long the site
// holds one. Kept apart from kept-list.js, which the tests run without Next.
import { unstable_cache } from "next/cache";
import {
  accountApiOrigin,
  accountFeatures,
  paywallSetting,
} from "../services/account-switch.js";
import { neonAuth, sessionToken } from "./neon-auth.js";
import { handleReservedList } from "./reserved-analyses.js";

/** Held for everyone the plan opens it to: the last one is served, and renewed behind, after five minutes. */
export const keep = (name, read) =>
  unstable_cache(read, ["reserved-list", name], { revalidate: 300 })();

export const asPlan = (request, feature, read) =>
  handleReservedList(request, feature, read, {
    mode: paywallSetting(),
    account: {
      features: accountFeatures(),
      upstream: accountApiOrigin(),
      getToken: () => sessionToken(neonAuth()),
    },
  });
