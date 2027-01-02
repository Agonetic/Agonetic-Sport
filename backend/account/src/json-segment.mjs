// Shared syntax only. Each reader verifies its own signature, claims and lifetime.
export const SEGMENT = /^[A-Za-z0-9_-]+$/;
export const ACCOUNT_ID = /^[A-Za-z0-9_-]{1,64}$/;

/** The JSON object of a base64url segment, or null. */
export function decode(segment) {
  try {
    const value = JSON.parse(Buffer.from(segment, "base64url").toString("utf8"));
    return value !== null && typeof value === "object" && !Array.isArray(value) ? value : null;
  } catch {
    return null;
  }
}
