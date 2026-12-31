"use client";
// /assistant: the question, then its answer as it is written. The texts come from the server (i18n/assistant-server.js);
// the account keeps each conversation, and lists them beside this one (AssistantConversations.jsx).
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import {
  ASSISTANT_LEVEL,
  QUESTION_MAX,
} from "../../../shared/assistant-plans.js";
import { LEVELS } from "../../../shared/plan-access.js";
import { useAccount } from "../hooks/useAccount.js";
import { translate } from "../i18n/engine.js";
import { useI18n } from "../i18n/I18nProvider.jsx";
import { signInHref } from "../services/account-links.js";
import { accountApi, refreshSession } from "../services/account-state.js";
import { questionAbout, withoutQuestion } from "../services/assistant-about.js";
import {
  askAssistant,
  heldConversation,
  historyOf,
  holdConversation,
} from "../services/assistant-client.js";
import { usedNow } from "../services/assistant-conversations.js";
import { PLANS_PATH, paywallMode } from "../services/plan-access.js";
import AssistantAnswer from "./AssistantAnswer.jsx";
import AssistantChart from "./AssistantChart.jsx";
import {
  Conversations,
  ConversationsPanel,
  Plus,
} from "./AssistantConversations.jsx";
import DotLoader from "./DotLoader.jsx";
import s from "./AssistantChat.module.css";

const HERE = "/assistant";
/** The share of the week from which its ring is red, in %. */
const WEEK_LOW = 90;

const call = (...request) => accountApi().call(...request);
/** The account's week ({ level, used, resetsOn }: a share in %, a Monday), or null when that could not be read. */
const fetchAssistant = () => call("GET", "/assistant").catch(() => null);

function Arrow() {
  return (
    <svg viewBox="0 0 20 20" aria-hidden="true">
      <path d="M10 16V4.5M5 9.2l5-4.9 5 4.9" />
    </svg>
  );
}

/** The share of the week used: a small ring, red near its end. A mouse over it, a tap or the keyboard's focus says
 * the figure and when the week starts again. */
function Week({ used, share, reset }) {
  const [isOpen, setIsOpen] = useState(false);
  const node = useRef(null);
  useEffect(() => {
    if (!isOpen) return undefined;
    // A finger has no way out of the ring: a touch elsewhere closes it (Hint.jsx).
    const leave = (event) => {
      if (
        event.key
          ? event.key === "Escape"
          : !node.current?.contains(event.target)
      )
        setIsOpen(false);
    };
    document.addEventListener("pointerdown", leave);
    document.addEventListener("keydown", leave);
    return () => {
      document.removeEventListener("pointerdown", leave);
      document.removeEventListener("keydown", leave);
    };
  }, [isOpen]);
  const hover = (value) => (event) =>
    event.pointerType === "mouse" && setIsOpen(value);
  return (
    <button
      ref={node}
      type="button"
      className={s.week}
      data-low={used >= WEEK_LOW || undefined}
      aria-label={`${share}. ${reset}`}
      onPointerEnter={hover(true)}
      onPointerLeave={hover(false)}
      onFocus={(event) =>
        event.currentTarget.matches(":focus-visible") && setIsOpen(true)
      }
      onBlur={() => setIsOpen(false)}
      // A click's `detail` is 0 from the keyboard, whose focus opened it already.
      onClick={(event) =>
        event.nativeEvent.pointerType !== "mouse" &&
        event.detail > 0 &&
        setIsOpen(!isOpen)
      }
    >
      <svg viewBox="0 0 20 20" aria-hidden="true">
        <circle cx="10" cy="10" r="8" />
        {used > 0 && (
          <circle
            cx="10"
            cy="10"
            r="8"
            pathLength="100"
            strokeDasharray={`${used} 100`}
          />
        )}
      </svg>
      {isOpen && (
        <span role="tooltip">
          {share}
          <small>{reset}</small>
        </span>
      )}
    </button>
  );
}

function Turn({ turn, copy, onRetry, last }) {
  const { t } = useI18n();
  const { running, answer, steps, stop, error } = turn;
  const step = steps.at(-1);
  const named = (one) =>
    `${copy.tools[one.tool] ?? copy.thinking}${one.subject ? `, ${one.subject}` : ""}`;
  // While it reads, the read under way; once it writes, what the answer was drawn from.
  const read = answer || !running ? [...new Set(steps.map(named))] : [];
  return (
    <article className={s.turn} data-last={last || undefined}>
      <h2>{turn.question}</h2>
      {running && !answer ? (
        <p className={s.step}>
          <DotLoader>{step ? named(step) : copy.thinking}</DotLoader>
        </p>
      ) : (
        read.length > 0 && <p className={s.step}>{read.join(" · ")}</p>
      )}
      {turn.charts?.map((chart, index) => (
        <AssistantChart key={index} chart={chart} copy={copy.chart} />
      ))}
      <div className={s.answer} aria-live="polite" aria-busy={Boolean(running)}>
        <AssistantAnswer text={answer} isWriting={running} />
      </div>
      {error ? (
        <p className={s.note} role="alert">
          {copy.failed} {error.refunded && copy.uncounted}
          {onRetry && (
            <button type="button" className={s.pill} onClick={onRetry}>
              {t("errors.retry")}
            </button>
          )}
        </p>
      ) : (
        copy[stop] && <p className={s.note}>{copy[stop]}</p>
      )}
    </article>
  );
}

export default function AssistantChat({ copy }) {
  const { t, lang, locale } = useI18n();
  const { status, user } = useAccount();
  const [turns, setTurns] = useState([]);
  // The name of the conversation on the page, and the account's others, the last one used first.
  const [id, setId] = useState(null);
  const [list, setList] = useState([]);
  const [isListOpen, setIsListOpen] = useState(false);
  const [hasFailed, setHasFailed] = useState(false);
  const wanted = useRef(null);
  const [text, setText] = useState("");
  // Where the visitor comes back to after signing in: with the question a page wrote for them, if any.
  const [here, setHere] = useState(HERE);
  // The account's week, null until read. The assistant belongs to the paid plans: `isOffered`, somebody without one
  // reads which plans have it.
  const [quota, setQuota] = useState(null);
  const field = useRef(null);
  const thread = useRef(null);
  const running = useRef(null);
  const isRunning = Boolean(turns.at(-1)?.running);

  useEffect(() => {
    // Keep words typed into the server-rendered field. A suggested question only fills an empty field.
    const suggested =
      questionAbout(location.search, copy.about, { lang, locale }) ||
      new URLSearchParams(location.search).get("q");
    setText(field.current?.value || suggested?.slice(0, QUESTION_MAX) || "");
    if (suggested) setHere(HERE + location.search);
    refreshSession().then(({ status }) => {
      // A question from another page begins its own conversation; the last one is in the list.
      if (status !== "signed-in" || suggested) return;
      const held = heldConversation();
      setId(held.id);
      setTurns(held.turns);
    });
    return () => running.current?.abort();
    // Once, at the opening: the address is the one the page was opened with.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const accountId = user?.id;
  useEffect(() => {
    if (!accountId) return undefined;
    let isHere = true;
    fetchAssistant().then((answer) => isHere && answer && setQuota(answer));
    // Without them the page still answers.
    call("GET", "/conversations").then(
      ({ conversations }) => isHere && setList(conversations),
      () => {},
    );
    return () => {
      isHere = false;
      setList([]);
    };
  }, [accountId]);
  // The field grows with what is typed, to eight lines.
  useEffect(() => {
    const node = field.current;
    if (!node) return;
    node.style.height = "auto";
    node.style.height = `${node.scrollHeight}px`;
  }, [text, status]);

  // The question just asked goes to the top, its answer is read below it; one refused gives the place back. A
  // conversation opened again shows its last question the same way.
  const hasAsked = useRef(false);
  useEffect(() => {
    if (!hasAsked.current) return;
    if (turns.length > 1)
      thread.current?.lastElementChild?.scrollIntoView({ block: "start" });
    else scrollTo(0, 0);
  }, [turns.length, id]);

  const change = (patch) =>
    setTurns((all) => {
      const last = all.at(-1);
      return [...all.slice(0, -1), { ...last, ...patch(last) }];
    });
  /** The end of a turn: what it became is kept for a reload. */
  const close = (name, patch) =>
    setTurns((all) => {
      const next = [
        ...all.slice(0, -1),
        { ...all.at(-1), ...patch, running: false },
      ];
      holdConversation(name, next);
      return next;
    });

  async function ask(asked, before = turns) {
    const question = asked.trim();
    if (!question || running.current) return;
    const controller = (running.current = new AbortController());
    const name = (before.length && id) || crypto.randomUUID();
    const isInList = () => setList((all) => usedNow(all, name, question));
    wanted.current = null;
    setId(name);
    hasAsked.current = true;
    setText("");
    // Asked: a reload shows its answer, not the question again.
    history.replaceState(null, "", HERE + withoutQuestion(location.search));
    setTurns([...before, { question, answer: "", steps: [], running: true }]);
    // The words come faster than the page is drawn: one drawing a frame.
    let written = "",
      frame = 0;
    const draw = () => {
      frame = 0;
      const answer = written;
      change(() => ({ answer }));
    };
    try {
      const end = await askAssistant(
        {
          question,
          history: historyOf(before),
          lang,
          conversation: name,
        },
        {
          signal: controller.signal,
          on(name, data) {
            if (name === "step")
              change((turn) => ({ steps: [...turn.steps, data] }));
            else if (name === "chart")
              change((turn) => ({ charts: [...(turn.charts ?? []), data] }));
            else if (name === "text") written += data.text ?? "";
            else if (name === "reset") written = "";
            if (name === "text" || name === "reset")
              frame ||= requestAnimationFrame(draw);
          },
        },
      );
      cancelAnimationFrame(frame);
      if (end.data.kept) isInList();
      close(name, {
        answer: written,
        ...(end.name === "done"
          ? { stop: end.data.stop }
          : { error: end.data, answer: "", charts: undefined }),
      });
      const { used, resetsOn } = end.data;
      if (resetsOn) setQuota((was) => ({ ...was, used, resetsOn }));
    } catch (error) {
      cancelAnimationFrame(frame);
      if (controller.signal.aborted) {
        // Kept up to here, as a whole answer is.
        if (written.trim()) isInList();
        close(name, { answer: written, stop: "stopped" });
        fetchAssistant().then((answer) => answer && setQuota(answer));
      } else if (
        ["QUOTA_REACHED", "LEVEL_REQUIRED"].includes(error.code) ||
        error.status === 401
      ) {
        // Not asked: the question goes back to its field.
        setTurns(before);
        setText(question);
        if (error.status === 401) refreshSession({ force: true });
        else if (error.code === "LEVEL_REQUIRED") setQuota({ level: 1 });
        else setQuota({ ...error.details, used: 100 });
      } else
        close(name, {
          error: { retry: error.retry },
          answer: "",
          charts: undefined,
        });
    } finally {
      running.current = null;
    }
  }

  function begin() {
    wanted.current = null;
    setIsListOpen(false);
    setId(null);
    setTurns([]);
    holdConversation(null, []);
    field.current?.focus();
  }
  async function open(name) {
    wanted.current = name;
    setHasFailed(false);
    try {
      const held = await call("POST", "/conversations/open", {
        body: { id: name },
      });
      // Another one was chosen meanwhile, or a question asked.
      if (wanted.current !== name) return;
      hasAsked.current = true;
      setIsListOpen(false);
      setId(name);
      setTurns(held.turns);
      holdConversation(name, held.turns);
    } catch (error) {
      // Deleted from another window.
      if (error.status === 404)
        setList((all) => all.filter((one) => one.id !== name));
      else if (wanted.current === name) setHasFailed(true);
    }
  }
  async function remove(name) {
    const before = list;
    setHasFailed(false);
    setList(list.filter((one) => one.id !== name));
    try {
      await call("POST", "/conversations/delete", { body: { id: name } });
      if (name === id) begin();
    } catch {
      setList(before);
      setHasFailed(true);
    }
  }

  const say = (key, values) => translate(copy, key, values, lang);
  const { level, used, resetsOn } = quota ?? {};
  const spent = used >= 100;
  const isOffered =
    status === "signed-out" || Boolean(quota && !(level >= ASSISTANT_LEVEL));
  // The week starts on a Monday at midnight UTC: said at the reader's own hour, which may be a Sunday's.
  const reset =
    resetsOn &&
    new Intl.DateTimeFormat(locale, {
      weekday: "long",
      day: "numeric",
      month: "long",
      hour: "2-digit",
      minute: "2-digit",
    }).format(new Date(`${resetsOn}T00:00:00Z`));
  const isEmpty = turns.length === 0;
  const hasList = list.length > 0;
  const past = (
    <Conversations
      copy={copy}
      list={list}
      current={id}
      isBusy={isRunning}
      hasFailed={hasFailed}
      onFresh={begin}
      onOpen={open}
      onDelete={remove}
    />
  );

  return (
    <div className={s.shell} data-list={hasList || undefined}>
      {hasList && (
        <nav className={s.side} aria-label={copy.conversations}>
          {past}
        </nav>
      )}
      {hasList && isListOpen && (
        <ConversationsPanel
          label={copy.conversations}
          onClose={() => setIsListOpen(false)}
        >
          {past}
        </ConversationsPanel>
      )}
      <div className={s.page} data-empty={isEmpty || undefined}>
        <header className={s.head}>
          <h1>
            {copy.title}
            <span className={s.dot} aria-hidden="true" />
          </h1>
          {(hasList || !isEmpty) && (
            <div className={s.tools}>
              {hasList && (
                <button
                  type="button"
                  className={s.pill}
                  onClick={() => setIsListOpen(true)}
                >
                  {copy.conversations}
                </button>
              )}
              {!isEmpty && (
                <button
                  type="button"
                  className={`${s.pill} ${s.fresh}`}
                  aria-label={copy.fresh}
                  disabled={isRunning}
                  onClick={begin}
                >
                  <Plus />
                  <span>{copy.fresh}</span>
                </button>
              )}
            </div>
          )}
        </header>
        {!isEmpty && (
          <div className={s.thread} ref={thread}>
            {turns.map((turn, index) => (
              <Turn
                key={index}
                turn={turn}
                copy={copy}
                last={index === turns.length - 1}
                onRetry={
                  index === turns.length - 1 && turn.error?.retry !== false
                    ? () => ask(turn.question, turns.slice(0, -1))
                    : null
                }
              />
            ))}
          </div>
        )}
        <p className="sr-only" role="status">
          {!isEmpty && !isRunning && !turns.at(-1).error && copy.ready}
        </p>
        <div className={s.foot}>
          {isOffered ? (
            <div className={s.closed}>
              <p>{copy.offer}</p>
              {paywallMode() && (
                <Link
                  prefetch={false}
                  className={`${s.pill} ${s.main}`}
                  href={PLANS_PATH}
                >
                  {t("account.plan.see")}
                </Link>
              )}
              {status === "signed-out" && (
                <Link
                  prefetch={false}
                  className={s.pill}
                  href={signInHref(here)}
                >
                  {t("account.signIn")}
                </Link>
              )}
            </div>
          ) : spent && !isRunning ? (
            <div className={s.closed} role="status">
              <p>{say("spent", { date: reset })}</p>
              {paywallMode() && !(level >= LEVELS.pro) && (
                <Link
                  prefetch={false}
                  className={`${s.pill} ${s.main}`}
                  href={PLANS_PATH}
                >
                  {t("account.plan.see")}
                </Link>
              )}
            </div>
          ) : (
            <form
              className={s.form}
              onSubmit={(event) => {
                event.preventDefault();
                if (isRunning) running.current?.abort();
                else ask(text);
              }}
            >
              <textarea
                ref={field}
                rows={1}
                value={text}
                maxLength={QUESTION_MAX}
                placeholder={copy.question}
                aria-label={copy.question}
                enterKeyHint="send"
                onChange={(event) => setText(event.target.value)}
                onKeyDown={(event) => {
                  if (
                    event.key !== "Enter" ||
                    event.shiftKey ||
                    event.nativeEvent.isComposing
                  )
                    return;
                  event.preventDefault();
                  if (!isRunning) ask(text);
                }}
              />
              {used >= 0 && (
                <Week
                  used={used}
                  share={say("week", {
                    share: new Intl.NumberFormat(locale, {
                      style: "percent",
                    }).format(used / 100),
                  })}
                  reset={say("reset", { date: reset })}
                />
              )}
              <button
                type="submit"
                aria-label={isRunning ? copy.stop : copy.send}
                disabled={
                  !isRunning && (!text.trim() || status !== "signed-in")
                }
              >
                {isRunning ? <i /> : <Arrow />}
              </button>
            </form>
          )}
          {isEmpty && !spent && (
            <ul className={s.examples}>
              {copy.examples.map((example) => (
                <li key={example}>
                  {isOffered ? (
                    <span>{example}</span>
                  ) : (
                    <button
                      type="button"
                      disabled={status !== "signed-in"}
                      onClick={() => ask(example)}
                    >
                      {example}
                    </button>
                  )}
                </li>
              ))}
            </ul>
          )}
          <p className={s.made}>{copy.made}</p>
        </div>
      </div>
    </div>
  );
}
