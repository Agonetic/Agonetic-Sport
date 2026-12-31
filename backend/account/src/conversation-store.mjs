/**
 * The store's commands for the assistant's conversations (sql/011): kept by the assistant when an answer ends, listed,
 * opened and deleted by their account alone. Whatever the plan: a person who leaves theirs still reads and deletes
 * what they asked. Failure modes: FAILURE_MODES.md, section 19.
 */
import { QUESTION_MAX } from "../../../dashboard/shared/assistant-plans.js";

/**
 * What an account keeps: so many conversations, and so many bytes of text and charts in all. Past either, the one left
 * alone the longest goes first. The bytes also keep the account's export under what a function may answer (6 MB).
 */
export const CONVERSATIONS_MAX = 200;
export const BYTES_MAX = 3_000_000;
/** The longest title, cut from the first question. */
const TITLE_MAX = 80;
/** The longest answer: far above what the model may write (backend/assistant/src/agent/loop.mjs, maxTokens). */
const ANSWER_MAX = 60_000;
const SHOWN_MAX = 200_000;
export const STOPS = ["end", "length", "stopped"];

const UUID = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;
export const isConversationId = (value) => typeof value === "string" && UUID.test(value);
const isText = (value, most) => typeof value === "string" && value.trim() !== "" && value.length <= most && value.isWellFormed() && !value.includes("\0");
const isList = (value) => Array.isArray(value) && JSON.stringify(value).length <= SHOWN_MAX;
const isOne = (c) => isConversationId(c.conversationId);

export const CONVERSATION_COMMANDS = {
  listConversations: { required: [], optional: [] },
  openConversation: { required: ["conversationId"], optional: [], isValid: isOne },
  deleteConversation: { required: ["conversationId"], optional: [], isValid: isOne },
  keepTurn: {
    required: ["conversationId", "turnId", "isFirst", "question", "answer", "stop", "steps", "charts"],
    optional: [],
    // A character may take two units.
    isValid: (c) => isOne(c) && isConversationId(c.turnId) && typeof c.isFirst === "boolean" && isText(c.question, 2 * QUESTION_MAX) && isText(c.answer, ANSWER_MAX) && STOPS.includes(c.stop) && isList(c.steps) && isList(c.charts),
  },
};

/** The first question on one line, cut between two characters. */
export const titleOf = (question) => {
  const all = [...question.trim().replace(/\s+/g, " ")];
  return all.length > TITLE_MAX ? `${all.slice(0, TITLE_MAX - 1).join("").trimEnd()}…` : all.join("");
};

const LIST_SQL = "SELECT conversation_id, title, updated_at FROM account.assistant_conversations WHERE account_id = $1 ORDER BY updated_at DESC, conversation_id";
const TURNS_SQL = "SELECT conversation_id, asked_at, question, answer, stop, steps, charts FROM account.assistant_turns WHERE account_id = $1";
const PRUNE_SQL = `DELETE FROM account.assistant_conversations c USING (
    SELECT conversation_id, row_number() OVER w AS place, sum(bytes) OVER w AS total
    FROM account.assistant_conversations WHERE account_id = $1
    WINDOW w AS (ORDER BY conversation_id = $2 DESC, updated_at DESC, conversation_id)) k
  WHERE c.account_id = $1 AND c.conversation_id = k.conversation_id AND k.conversation_id <> $2 AND (k.place > $3 OR k.total > $4)`;

const headOf = (row) => ({ id: row.conversation_id, title: row.title, updatedAt: row.updated_at.toISOString() });
const turnOf = ({ question, answer, stop, steps, charts }) => ({ question, answer, stop, steps, ...(charts.length && { charts }) });

/** `transaction` and `Refusal` are the store's own (store.mjs). */
export function conversationCommands({ transaction, Refusal, limits = { conversations: CONVERSATIONS_MAX, bytes: BYTES_MAX } }) {
  return {
    listConversations: (id) => transaction(id, async (client) => ({ conversations: (await client.query(LIST_SQL, [id])).rows.map(headOf) }), { write: false }),
    openConversation: (id, { conversationId }) =>
      transaction(id, async (client) => {
        const head = (await client.query("SELECT conversation_id, title, updated_at FROM account.assistant_conversations WHERE account_id = $1 AND conversation_id = $2", [id, conversationId])).rows[0];
        if (!head) throw new Refusal("CONVERSATION_GONE", "no such conversation");
        const { rows } = await client.query(`${TURNS_SQL} AND conversation_id = $2 ORDER BY asked_at, turn_id`, [id, conversationId]);
        return { ...headOf(head), turns: rows.map(turnOf) };
      }, { write: false }),
    deleteConversation: (id, { conversationId }) =>
      transaction(id, async (client) => ({ deleted: (await client.query("DELETE FROM account.assistant_conversations WHERE account_id = $1 AND conversation_id = $2", [id, conversationId])).rowCount === 1 }), { write: true }),
    /**
     * One answered question kept: { kept }. Only the first one makes its conversation, so that a conversation deleted
     * elsewhere while it goes on stays deleted. Sent again after a lost reply, it is found and nothing is added.
     */
    keepTurn: (id, { conversationId, turnId, isFirst, question, answer, stop, steps, charts }) =>
      transaction(id, async (client) => {
        const shown = [JSON.stringify(steps), JSON.stringify(charts)];
        const bytes = [question, answer, ...shown].reduce((sum, text) => sum + Buffer.byteLength(text), 0);
        if (isFirst)
          await client.query("INSERT INTO account.assistant_conversations (account_id, conversation_id, title) VALUES ($1, $2, $3) ON CONFLICT DO NOTHING", [id, conversationId, titleOf(question)]);
        const { rowCount } = await client.query(
          `INSERT INTO account.assistant_turns (account_id, conversation_id, turn_id, asked_at, question, answer, stop, steps, charts)
           SELECT account_id, conversation_id, $3, statement_timestamp(), $4, $5, $6, $7::jsonb, $8::jsonb FROM account.assistant_conversations
           WHERE account_id = $1 AND conversation_id = $2 AND bytes + $9 <= $10
           ON CONFLICT DO NOTHING`,
          [id, conversationId, turnId, question, answer, stop, ...shown, bytes, limits.bytes],
        );
        if (!rowCount)
          return { kept: Boolean((await client.query("SELECT 1 FROM account.assistant_turns WHERE account_id = $1 AND conversation_id = $2 AND turn_id = $3", [id, conversationId, turnId])).rowCount) };
        await client.query("UPDATE account.assistant_conversations SET bytes = bytes + $3, updated_at = statement_timestamp() WHERE account_id = $1 AND conversation_id = $2", [id, conversationId, bytes]);
        await client.query(PRUNE_SQL, [id, conversationId, limits.conversations, limits.bytes]);
        return { kept: true };
      }, { write: true }),
  };
}

/** Every conversation of one account, for its export. */
export async function conversationsExportOf(client, id) {
  const heads = (await client.query("SELECT conversation_id, title, created_at, updated_at FROM account.assistant_conversations WHERE account_id = $1 ORDER BY created_at, conversation_id", [id])).rows;
  const turns = Map.groupBy((await client.query(`${TURNS_SQL} ORDER BY asked_at, turn_id`, [id])).rows, (row) => row.conversation_id);
  return heads.map((head) => ({
    title: head.title,
    createdAt: head.created_at.toISOString(),
    updatedAt: head.updated_at.toISOString(),
    turns: (turns.get(head.conversation_id) ?? []).map((row) => ({ askedAt: row.asked_at.toISOString(), ...turnOf(row) })),
  }));
}
