/**
 * The browser's side of the assistant: one question to /api/assistant and the events of its answer (the contract is
 * backend/assistant/README.md), and the conversation on the page, held by this tab. Tests: tests/assistant-page.test.mjs.
 */
import { CONVERSATION_KEY, forgetConversation } from "./account-hint.js";

/** What the assistant is told again of the conversation, and the most of an old answer it needs. */
export const TURNS_TOLD = 6;
const ANSWER_TOLD = 4000;
/** The turns this tab keeps: a reload shows them at once. The whole conversation is in the account. */
const TURNS_KEPT = 60;

/** The last turns that have an answer, as the assistant reads them. */
export const historyOf = (turns) =>
  turns
    .filter((turn) => turn.answer && !turn.error)
    .slice(-TURNS_TOLD)
    .map(({ question, answer }) => ({
      question,
      // Never half of an emoji: the assistant refuses a text that is not well formed.
      answer: answer.slice(0, ANSWER_TOLD).replace(/[\ud800-\udbff]$/, ""),
    }));

/** The complete events of an SSE text, and what is left of it. */
export function eventsOf(buffer) {
  const parts = buffer.replaceAll("\r\n", "\n").split("\n\n");
  const rest = parts.pop();
  const events = [];
  for (const part of parts) {
    let name = "message";
    const data = [];
    for (const line of part.split("\n")) {
      if (line.startsWith("event:")) name = line.slice(6).trim();
      else if (line.startsWith("data:")) data.push(line.slice(5).trim());
    }
    if (!data.length) continue;
    try {
      events.push({ name, data: JSON.parse(data.join("\n")) });
    } catch {}
  }
  return { events, rest };
}

/**
 * Asks, and gives each event to `on(name, data)`. Resolves with the last one, { name: "done" | "error", data }; an
 * answer that ends without either is an error. A refusal before the answer is thrown (`status`, `code`, `retry`,
 * and the quota's own words in `details`), as is an abort.
 */
export async function askAssistant(body, { signal, on, fetch: ask = fetch }) {
  const response = await ask("/api/assistant", {
    method: "POST",
    headers: {
      "content-type": "application/json",
      // The hours of the answer are this reader's own.
      "x-vega-zone": Intl.DateTimeFormat().resolvedOptions().timeZone ?? "",
    },
    body: JSON.stringify(body),
    cache: "no-store",
    credentials: "same-origin",
    signal,
  });
  if (!response.ok) {
    const details = (await response.json().catch(() => null))?.error ?? {};
    throw Object.assign(new Error(details.message), {
      status: response.status,
      code: details.code,
      retry: details.retry === true,
      details,
    });
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    buffer += done ? decoder.decode() : decoder.decode(value, { stream: true });
    const { events, rest } = eventsOf(buffer);
    buffer = rest;
    for (const event of events) {
      if (event.name === "done" || event.name === "error") return event;
      on(event.name, event.data);
    }
    if (done) return { name: "error", data: { retry: true } };
  }
}

/** The conversation this tab holds: { id, turns }, `id` being its name in the account. */
export function heldConversation() {
  try {
    const { id, turns } = JSON.parse(sessionStorage.getItem(CONVERSATION_KEY));
    if (typeof id === "string" && Array.isArray(turns)) return { id, turns };
  } catch {}
  return { id: null, turns: [] };
}
export function holdConversation(id, turns) {
  try {
    const done = turns.filter((turn) => !turn.running).slice(-TURNS_KEPT);
    if (done.length)
      sessionStorage.setItem(
        CONVERSATION_KEY,
        JSON.stringify({ id, turns: done }),
      );
    else forgetConversation();
  } catch {}
}
