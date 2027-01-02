/**
 * What the assistant read before its answer (components/AssistantSteps.jsx), from its events `step` and `read`
 * (backend/assistant/README.md): { id, tool, subject, measure?, ok?, found? }. A turn kept before 31 December 2026 has
 * the tool and the subject alone. Tests: tests/assistant-steps.test.mjs.
 */
import { isPage } from "./assistant-text.js";

/** The steps once this event came: a new one, or the end of the one it names. */
export const stepsAfter = (steps, name, data) =>
  name === "step"
    ? [...steps, data]
    : steps.map((step) => (step.id === data.id ? { ...step, ...data } : step));

/** Whether it is still being read. Without an `id`, nothing will say its end: a server from before `read`. */
export const isUnderWay = ({ id, ok }) => id !== undefined && ok === undefined;

/** The step in words, `page` when its subject has one, and what else it found, each with its page. */
export function wordsOf({ tool, subject, measure, found = [] }, copy, nameOf) {
  const pages = found.filter(({ page }) => isPage(page));
  return {
    label: copy.tools[tool] ?? copy.thinking,
    subject,
    page: pages.find(({ name }) => name === subject)?.page,
    measure: measure && nameOf(measure),
    others: pages.filter(({ name }) => name !== subject),
  };
}

/** The whole reading in one line: a single step with its subject, several as the kinds of reads they were, each once. */
export function lineOf(steps, copy) {
  const labels = steps.map(({ tool }) => copy.tools[tool] ?? copy.thinking);
  return steps.length === 1
    ? [[labels[0], steps[0].subject].filter(Boolean).join(", ")]
    : [...new Set(labels)];
}
