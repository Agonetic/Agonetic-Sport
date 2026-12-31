/**
 * One question, from the reader's words to the last word of the answer: the model asks for tools, they are read, their
 * results go back, until it answers. The conversation only grows: a thinking block sent back after an edit of what
 * precedes it is refused by the API. Failure modes: FAILURE_MODES.md, section 3.
 */
import Anthropic from "@anthropic-ai/sdk";
import { AGENT_TOOLS } from "../tools/index.mjs";
import { METRICS } from "../tools/players.mjs";
import { costOf } from "./cost.mjs";
import { createLinks } from "./links.mjs";
import { createNames, ID } from "./names.mjs";
import { createNext } from "./next.mjs";
import { askedOf, TOOL_DEFINITIONS } from "./prompt.mjs";

export const LIMITS = Object.freeze({
  /** Tool calls a question may make: one or two for a figure, up to this for « why » or « find me a player who ». */
  calls: 12,
  /** Millionths of a dollar past which a question reads nothing more and answers with what it has: a third of Plus's week. */
  cost: 80_000,
  /** Tokens of one turn, its thinking included; doubled once when a turn is cut before its first word. */
  maxTokens: 6000,
  /** Characters of one tool's result. The largest known, a league's table, is under 6,000. */
  result: 24_000,
  /** The whole question, in milliseconds. The function's own timeout is above it. */
  timeMs: 140_000,
  /** Charts shown with one answer. */
  charts: 2,
  /** Turns sent again after a broken one, in the whole question. */
  retries: 1,
});
const LAST_WORD = "Tu as assez lu pour cette question. Réponds maintenant avec ce que tu as, et dis ce qui manque.";

/** What a tool call is about, in a name the reader knows, or null; `names`: those of the identifiers already read (names.mjs). */
export function subjectOf(input, names) {
  const asked = input.texte ?? input.joueur ?? input.a_la_place_de ?? input.club ?? input.match ?? input.selection ?? input.hypotheses?.[0]?.club ?? input.competition ?? input.competitions?.[0];
  if (typeof asked !== "string") return null;
  return (ID.test(asked) ? (names.get(asked) ?? null) : asked)?.slice(0, 60) ?? null;
}

function add(total, usage) {
  total.input += usage?.input_tokens ?? 0;
  total.written += usage?.cache_creation_input_tokens ?? 0;
  total.cached += usage?.cache_read_input_tokens ?? 0;
  total.output += usage?.output_tokens ?? 0;
}
const known = (object) => Object.fromEntries(Object.entries(object ?? {}).filter(([, value]) => value !== null && value !== undefined));

/** Refused for what we sent or for our account, where sending again changes nothing. */
const isOurs = (error) => error instanceof Anthropic.APIError && error.status >= 400 && error.status < 500 && ![408, 409, 429].includes(error.status);

/**
 * `messages`: the earlier turns and the question; `system`: systemOf(...); `run(name, input, { isDrawn, spend })`:
 * runTool under the reader's pass, on AGENT_TOOLS; `emit(event, data)`: `step`, `read`, `chart`, `text`, `reset` and `next` (README.md); `names`:
 * createNames, told of what the reads hold; `signal`: aborted when the reader leaves.
 *
 * Gives { stop, fault?, reason?, hasText, usage, tools, turns, models, cutLinks? } and throws nothing the outside can
 * cause. `cutLinks`: how many links to a page no tool gave were left as their words.
 * `stop`: `end`, `length` (cut, some text shown), `refused`, `failed` (nothing shown; `fault` says why), `left`.
 */
export async function answerQuestion({ client, model, effort, system, messages, run, emit, names = createNames(), signal = null, limits: given = {}, deadline = AbortSignal.timeout(given.timeMs ?? LIMITS.timeMs) }) {
  const limits = { ...LIMITS, ...given };
  const over = signal ? AbortSignal.any([signal, deadline]) : deadline;
  const conversation = [...messages];
  const links = createLinks(messages.filter((m) => m.role === "assistant").map((m) => m.content), names);
  const next = createNext();
  const usage = { input: 0, written: 0, cached: 0, output: 0 };
  const tools = [];
  const models = new Set();
  /** Names of the exceptions our own reads threw: a bug to look for, whatever the answer. */
  const faults = [];
  let calls = 0,
    charts = 0,
    turns = 0,
    pauses = 0,
    retries = limits.retries,
    maxTokens = limits.maxTokens,
    isToldToEnd = false,
    mayRead = true,
    hasBegun = false,
    hasText = false;

  const end = (stop, more = {}) => ({ stop, ...more, hasText, usage, tools, turns, models: [...models], ...(faults.length && { faults }), ...(links.cut && { cutLinks: links.cut }) });
  const show = (text) => {
    if (!text) return;
    hasText = true;
    emit("text", { text });
  };
  const withdraw = () => {
    links.drop();
    next.drop();
    if (hasText) emit("reset", {});
    hasText = false;
  };
  /** Why the work stopped when it was told to; null when it was not. */
  const stopped = () => {
    if (signal?.aborted) return end("left");
    if (!deadline.aborted) return null;
    return hasText ? end("length") : end("failed", { fault: "ASSISTANT_TIMEOUT" });
  };

  async function turn() {
    hasBegun = false;
    const stream = client.beta.messages.stream(
      {
        model,
        max_tokens: maxTokens,
        output_config: { effort },
        system,
        tools: TOOL_DEFINITIONS,
        // `none` is not a forced call, which these models refuse; it costs the kept messages, so only as a last resort.
        ...(!mayRead && { tool_choice: { type: "none" } }),
        messages: conversation,
        // The question's own turns: each one reads what the one before wrote.
        cache_control: { type: "ephemeral" },
      },
      { signal: over },
    );
    let spent = null;
    try {
      for await (const event of stream) {
        // The SDK can still yield events buffered before it received the abort.
        over.throwIfAborted();
        hasBegun = true;
        if (event.type === "message_start") spent = event.message.usage;
        else if (event.type === "message_delta") spent = { ...spent, ...known(event.usage) };
        else if (event.type === "content_block_delta" && event.delta.type === "text_delta") show(links.push(next.push(event.delta.text)));
      }
      over.throwIfAborted();
      show(links.push(next.end()) + links.end());
      return await stream.finalMessage();
    } finally {
      add(usage, spent);
    }
  }

  async function read({ id, name, input: sent }) {
    const { input, isDrawn } = askedOf(name, sent);
    over.throwIfAborted();
    const result = (value, isOk) => ({ type: "tool_result", tool_use_id: id, content: JSON.stringify(value), ...(!isOk && { is_error: true }) });
    calls += 1;
    const step = calls;
    if (calls > limits.calls) return result({ erreur: "Trop de lectures pour une question : répondre avec ce qui est lu." }, false);
    // The input was streamed unchecked: one the schema refuses may be a cut one, and never reaches a read.
    const isValid = Object.hasOwn(AGENT_TOOLS, name) && AGENT_TOOLS[name].input.safeParse(input).success;
    if (isValid) {
      tools.push(name);
      emit("step", { id: step, tool: name, subject: subjectOf(input, names), ...(METRICS[input.statistique] && { measure: METRICS[input.statistique] }) });
    }
    /** What the reader sees of a read that ended: the first names it gave. */
    const seen = (isOk, found = []) => isValid && emit("read", { id: step, ok: isOk, ...(found.length && { found }) });
    let out;
    try {
      over.throwIfAborted();
      out = await run(name, input, { isDrawn, spend: (more) => add(usage, more) });
      over.throwIfAborted();
    } catch (error) {
      if (over.aborted) throw error;
      faults.push(error?.name ?? "Error");
      out = { ok: false, value: { erreur: "Donnée momentanément indisponible." } };
    }
    if (!isValid) return result({ ...out.value, INVALID_JSON: JSON.stringify(sent ?? null).slice(0, 500) }, false);
    if (JSON.stringify(out.value).length > limits.result) {
      seen(false);
      return result({ erreur: "Résultat trop long : demander moins de lignes ou une seule saison." }, false);
    }
    links.learn(out.value);
    seen(out.ok, names.learn(out.value));
    if (!isDrawn || !out.ok) return result(out.value, out.ok);
    const isShown = Boolean(out.chart) && charts < limits.charts;
    if (isShown) {
      charts += 1;
      emit("chart", out.chart);
    }
    return result({ ...out.value, graphique: isShown ? "affiché au lecteur" : "pas affiché" }, true);
  }
  /** The broken turn sent once more, the same: false when that was already done. */
  const again = () => {
    withdraw();
    retries -= 1;
    return retries >= 0;
  };

  for (;;) {
    let message;
    try {
      over.throwIfAborted();
      message = await turn();
      over.throwIfAborted();
    } catch (error) {
      const why = stopped();
      if (why) return why;
      const reason = `${error?.status ?? ""} ${error?.type ?? error?.name ?? "Error"}`.trim();
      // Before its first event, the SDK already sent the request again where that helps; after it, nobody has.
      if (hasBegun && again()) continue;
      withdraw();
      return end("failed", { fault: isOurs(error) ? "ASSISTANT_UNAVAILABLE" : "ASSISTANT_BUSY", reason });
    }
    turns += 1;
    models.add(message.model);
    const reason = message.stop_reason;
    const asked = message.content.filter((block) => block.type === "tool_use");

    if (reason === "tool_use" && asked.length && mayRead) {
      // Words before a call are not the answer.
      withdraw();
      let results;
      try {
        results = await Promise.all(asked.map(read));
      } catch (error) {
        const why = stopped();
        if (why) return why;
        throw error;
      }
      conversation.push({ role: "assistant", content: message.content });
      if (isToldToEnd) mayRead = false;
      if ((calls >= limits.calls || costOf(usage, model) >= limits.cost) && !isToldToEnd) {
        isToldToEnd = true;
        results.push({ type: "text", text: LAST_WORD });
      }
      conversation.push({ role: "user", content: results });
      continue;
    }
    if ((reason === "end_turn" || reason === "stop_sequence") && hasText) {
      if (next.questions.length) emit("next", { questions: next.questions });
      return end("end");
    }
    // Declined. No older model is asked instead, on purpose: what was said before is not to be kept.
    if (reason === "refusal") {
      withdraw();
      return end("refused", { reason: message.stop_details?.category ?? undefined });
    }
    // Only tools run by the API pause a turn, and none is declared: resumed as documented all the same, three times.
    if (reason === "pause_turn" && pauses < 3) {
      pauses += 1;
      conversation.push({ role: "assistant", content: message.content });
      continue;
    }
    if (reason === "max_tokens" || reason === "model_context_window_exceeded") {
      if (hasText && !asked.length) return end("length");
      maxTokens *= 2;
    }
    // Cut before a word, an empty answer, a schema not met, a stop unknown to this code: nothing of it is used.
    if (!again()) return end("failed", { fault: "ASSISTANT_NO_ANSWER", reason });
  }
}
