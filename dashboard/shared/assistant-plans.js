/**
 * What each plan may ask of the assistant and of the MCP server: the one place these numbers live.
 * Readers, no copy: the plans page, the account store that counts (backend/account/src/store.mjs), and the
 * two functions of backend/assistant. Changing a quota is one number here, then a Deploy and a site publication.
 *
 * Levels: 0 visitor, 1 free account, 2 Plus, 3 Pro, 4 founder (plan-access.js). A level without a line has no access.
 * `hour`, `week` (from Monday) and `month`: calendar, UTC.
 */
/**
 * The site's assistant: our model, our cost, so paid plans alone (the owner's choice, 29 December 2026). `week`: what the
 * model may cost us, in millionths of a dollar, whatever the number of questions (the owner's choice, 31 December 2026:
 * a dollar a month in Plus, three in Pro). An ordinary question costs about 9,200, a long conversation more. The reader sees a share of it, never the amount.
 */
export const ASSISTANT_PLANS = {
  2: { week: 230_000 },
  3: { week: 690_000 },
  4: { week: 5_000_000 },
};
/**
 * Countries (ISO-2) where the assistant is never open, whatever the plan: Anthropic does not serve its models to a person
 * who is there (https://www.anthropic.com/legal/supported-regions). Russia: the owner's choice, 31 December 2026. The
 * MCP server is not concerned: the model is the reader's own. A country added here needs its line in OFFERS too
 * (dashboard/frontend/src/services/visitor-offer.js), which is what tells the browser.
 */
export const ASSISTANT_CLOSED = ["RU"];
/** What an open question holds of the week until its cost is known, and keeps if its end is never told: an ordinary one. */
export const QUESTION_HELD = 10_000;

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
/** Applications one account may let in at a time: each time ChatGPT is added counts as one. The longest name of one. */
export const MCP_APPS_MAX = 30;
export const APP_NAME_MAX = 80;
/** The longest name of a key, and the longest question, in characters. */
export const KEY_NAME_MAX = 40;
export const QUESTION_MAX = 1000;

/**
 * The alerts an account may keep at a time (« préviens-moi quand… »): Agon makes them, so they come with its plans. A check
 * costs no question; an e-mail takes one of the 100 our sender gives in a day (backend/account/src/alert-store.mjs).
 */
export const ALERT_PLANS = { 2: 5, 3: 20, 4: 50 };
export const ALERT_TITLE_MAX = 120;
