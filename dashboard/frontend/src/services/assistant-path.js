/**
 * The assistant's addresses: /agon is a new conversation, /agon/<its name> one that the account keeps, for this account
 * alone. Tests: tests/assistant-page.test.mjs.
 */
export const ASSISTANT_PATH = "/agon";
const PAST = /^\/agon\/([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\/?$/;

/** The name of the conversation at an address, or null. */
export const conversationAt = (pathname) => PAST.exec(pathname)?.[1] ?? null;
export const conversationPath = (id) => `${ASSISTANT_PATH}/${id}`;

/* A match dossier's address, /dossiers/<its name>: open to whoever has the link. */
export { dossierAt, dossierPath } from "../../../shared/dossiers.js";
