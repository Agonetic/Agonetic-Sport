/**
 * What each plan may ask of the assistant and of the MCP server: the one place these numbers live.
 * Readers, no copy: the plans page, the account store that counts (backend/account/src/store.mjs), and the
 * two functions of backend/assistant. Changing a quota is one number here, then a Deploy and a site publication.
 *
 * Levels: 0 visitor, 1 free account, 2 Plus, 3 Pro, 4 founder (plan-access.js). A level without a line has no access.
 * `hour`, `day` and `month`: calendar, UTC.
 */
/** The site's assistant: our model, our cost, so paid plans alone (the owner's choice, 29 December 2026). */
export const ASSISTANT_PLANS = {
  2: { day: 10, month: 50 },
  3: { day: 20, month: 150 },
  4: { day: 100, month: 1000 },
};

/**
 * Questions without an answer given back to an account in a day when the model had already read something: past them
 * they count, or failing on purpose would be asking for free. One that cost nothing is always given back.
 */
export const REFUNDS_PER_DAY = 5;

/**
 * The MCP server, behind the plugins of Claude, ChatGPT and Google's applications: the reader's own model, so every
 * account has it, and each read gives what the account's plan opens (the owner's choice, 29 December 2026).
 */
export const MCP_PLANS = {
  1: { hour: 40, month: 500 },
  2: { hour: 100, month: 2000 },
  3: { hour: 200, month: 6000 },
  4: { hour: 300, month: 10000 },
};

/** The lowest level that opens each. */
export const ASSISTANT_LEVEL = Math.min(
  ...Object.keys(ASSISTANT_PLANS).map(Number),
);
export const MCP_LEVEL = Math.min(...Object.keys(MCP_PLANS).map(Number));

/** Personal keys one account may hold at a time. */
export const MCP_KEYS_MAX = 5;
/** The longest name of a key, and the longest question, in characters. */
export const KEY_NAME_MAX = 40;
export const QUESTION_MAX = 1000;
