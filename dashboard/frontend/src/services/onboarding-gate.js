/**
 * Whether the account onboarding popup opens (docs/COMPTES_SITE.md section 11). Every page of the site asks, so this file
 * holds that alone: the popup's own rules are in account-onboarding.js, which only the popup downloads.
 * Tests: tests/account-onboarding.test.mjs.
 */
import { ACCOUNT_PATH, SIGN_IN_PATH } from "./account-links.js";
import { STATIC_PAGES } from "./route-data.js";

/** Pages where the onboarding popup never opens (auth flow, account management, legal notices). */
export const ONBOARDING_EXCLUDED_PATHS = new Set([
  SIGN_IN_PATH,
  ACCOUNT_PATH,
  ...STATIC_PAGES,
]);

/** The page of an address with a name in it: a past conversation, /agon/<its name>, and a match dossier. */
const barePath = (pathname) =>
  typeof pathname === "string"
    ? pathname
        .replace(/^\/agon\/.*/, "/agon")
        .replace(/^\/dossiers\/.*/, "/dossiers/[id]")
        .replace(/\/+$/, "") || "/"
    : "/";

/** B1: whether the onboarding popup should open right now. */
export function shouldShowOnboarding({
  pathname,
  status,
  isOnboarded,
  syncOn,
} = {}) {
  if (!syncOn || status !== "signed-in" || isOnboarded !== false) return false;
  return !ONBOARDING_EXCLUDED_PATHS.has(barePath(pathname));
}
