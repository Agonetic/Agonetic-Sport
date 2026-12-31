/**
 * What a question costs us: the tokens the API says it used, at the price of the model that answered. The weekly limit
 * is counted on it, so a model without a price here cannot be set (VEGA_ASSISTANT_MODEL).
 */
/** Dollars per million tokens, that is millionths of a dollar per token: first-party API, December 2026. `written`: kept for five minutes. */
export const PRICES = {
  "claude-opus-5-6": { input: 4, written: 5, cached: 0.2, output: 20 },
  "claude-sonnet-5-6": { input: 2, written: 2.5, cached: 0.1, output: 10 },
  "claude-haiku-5-5": { input: 0.1, written: 0.125, cached: 0.01, output: 0.5 },
};

/** Millionths of a dollar, a whole number, never less than the bill. `usage`: { input, written, cached, output }. */
export function costOf(usage, model) {
  const price = PRICES[model];
  const exact = Object.keys(price).reduce((sum, kind) => sum + usage[kind] * price[kind], 0);
  return Math.ceil(Number(exact.toFixed(6)));
}
