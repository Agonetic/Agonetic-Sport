"use client";
// /agon: the question, what the assistant reads, then its answer as it is written. The texts come from the server
// (i18n/assistant-server.js); the account keeps each conversation and each alert, lists them beside this one
// (AssistantConversations.jsx) and gives each its address, /agon/<its name>.
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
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
import { isComparison } from "../services/assistant-chart.js";
import {
  askAssistant,
  heldConversation,
  historyOf,
  holdConversation,
} from "../services/assistant-client.js";
import { usedNow } from "../services/assistant-conversations.js";
import {
  ASSISTANT_PATH,
  conversationAt,
  conversationPath,
} from "../services/assistant-path.js";
import { stepsAfter } from "../services/assistant-steps.js";
import { PLANS_PATH, paywallMode } from "../services/plan-access.js";
import AssistantAnswer from "./AssistantAnswer.jsx";
import AssistantChart from "./AssistantChart.jsx";
import AssistantComparison from "./AssistantComparison.jsx";
import {
  Conversations,
  ConversationsPanel,
  Plus,
} from "./AssistantConversations.jsx";
import AssistantSteps from "./AssistantSteps.jsx";
import DotLoader from "./DotLoader.jsx";
import s from "./AssistantChat.module.css";

/** The share of the week from which its ring is red, in %. */
const WEEK_LOW = 90;

const call = (...request) => accountApi().call(...request);
/** The account's week ({ level, used, resetsOn }: a share in %, a Monday), or null when that could not be read. */
const fetchAssistant = () => call("GET", "/assistant").catch(() => null);
const fetchAlerts = () => call("GET", "/alerts").catch(() => null);
/** The tools that change the account's alerts, or may (backend/assistant/src/tools/alerts.mjs). */
const isAlerts = ({ tool }) =>
  tool === "creer_alerte" || tool === "mes_alertes";
/** Goes to an address of the assistant without leaving the page; the season the visitor browses stays. */
const goTo = (path, how = "pushState") => {
  const to = path + withoutQuestion(location.search);
  if (to !== location.pathname + location.search) history[how](null, "", to);
};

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

function Turn({ turn, copy, onRetry, onAsk, last }) {
  const { t } = useI18n();
  const { running, answer, steps, charts, stop, error, next } = turn;
  return (
    <article className={s.turn} data-last={last || undefined}>
      <h2>{turn.question}</h2>
      <AssistantSteps
        steps={steps}
        copy={copy}
        isRunning={running}
        isWaiting={Boolean(running && !answer && !charts)}
        seconds={turn.seconds}
      />
      {charts?.map((chart, index) => {
        const Chart = isComparison(chart)
          ? AssistantComparison
          : AssistantChart;
        return <Chart key={index} chart={chart} copy={copy.chart} />;
      })}
      {running && !answer && charts && (
        <p className={s.step}>
          <DotLoader>{copy.thinking}</DotLoader>
        </p>
      )}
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
      {onAsk && next && (
        <ul className={s.examples} aria-label={copy.next}>
          {next.map((question) => (
            <li key={question}>
              <button type="button" onClick={() => onAsk(question)}>
                {question}
              </button>
            </li>
          ))}
        </ul>
      )}
    </article>
  );
}

/** `isPast`: the page of a past conversation's address, for the server, which does not know which one. */
export default function AssistantChat({ copy, isPast }) {
  const { t, lang, locale } = useI18n();
  const at = conversationAt(usePathname());
  const { status, user } = useAccount();
  const [turns, setTurns] = useState([]);
  // The name of the conversation on the page, and the account's others, the last one used first.
  const [id, setId] = useState(null);
  const [list, setList] = useState([]);
  // What Agon watches for the account ({ max, alerts }), null until read.
  const [watched, setWatched] = useState(null);
  const [isListOpen, setIsListOpen] = useState(false);
  const [hasFailed, setHasFailed] = useState(false);
  // A past conversation on its way: "wait", then "failed" if it did not come. `isMissing`: the account has it no more.
  const [opening, setOpening] = useState(isPast || at ? "wait" : null);
  const [isMissing, setIsMissing] = useState(false);
  // The conversation on the page or on its way: what comes late for another one is left out.
  const shown = useRef(null);
  const [text, setText] = useState("");
  // Where the visitor comes back to after signing in: with the question a page wrote for them, if any.
  const [here, setHere] = useState(ASSISTANT_PATH);
  // The account's week, null until read. The assistant belongs to the paid plans: `isOffered`, somebody without one
  // reads which plans have it.
  const [quota, setQuota] = useState(null);
  // The account read can finish after a question. Its earlier usage or plan
  // must never replace a newer decision from the assistant.
  const pendingQuota = useRef(null);
  const readQuota = useCallback(() => {
    const read = fetchAssistant();
    pendingQuota.current = read;
    read.then((answer) => {
      if (pendingQuota.current === read && answer) setQuota(answer);
    });
  }, []);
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
    setHere(location.pathname + location.search);
    refreshSession();
    return () => {
      shown.current = null;
      running.current?.abort();
    };
    // Once, at the opening: the address is the one the page was opened with.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const accountId = user?.id;
  useEffect(() => {
    if (!accountId) return undefined;
    let isHere = true;
    readQuota();
    // Without them the page still answers.
    call("GET", "/conversations").then(
      ({ conversations }) => isHere && setList(conversations),
      () => {},
    );
    fetchAlerts().then((held) => isHere && held && setWatched(held));
    return () => {
      isHere = false;
      pendingQuota.current = null;
      setQuota(null);
      setList([]);
      setWatched(null);
    };
  }, [accountId, readQuota]);
  // The address says which conversation is on the page, however it came: a link, the list, the browser's own buttons.
  useEffect(() => {
    if (status === "signed-out") setOpening(null);
    if (!accountId || at === shown.current) return;
    if (at) open(at);
    else begin();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [at, accountId, status]);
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

  const change = (name, patch) =>
    shown.current === name &&
    setTurns((all) => {
      const last = all.at(-1);
      return [...all.slice(0, -1), { ...last, ...patch(last) }];
    });
  /** The end of a turn: what it became is kept for a reload. */
  const close = (name, patch) =>
    shown.current === name &&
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
    pendingQuota.current = null;
    const controller = (running.current = new AbortController());
    const name = (before.length && id) || crypto.randomUUID();
    /** In the account from now on: in the list, and at its own address. */
    const keep = () => {
      setList((all) => usedNow(all, name, question));
      if (shown.current === name) goTo(conversationPath(name), "replaceState");
    };
    shown.current = name;
    setId(name);
    setIsMissing(false);
    hasAsked.current = true;
    setText("");
    // Asked: a reload shows its answer, not the question again.
    goTo(location.pathname, "replaceState");
    setTurns([...before, { question, answer: "", steps: [], running: true }]);
    // The words come faster than the page is drawn: one drawing a frame.
    let written = "",
      frame = 0,
      hasAlerts = false,
      seconds;
    const began = Date.now();
    /** The answer is there: how long it was waited for. */
    const arrive = () =>
      (seconds ??= Math.max(1, Math.round((Date.now() - began) / 1000)));
    const draw = () => {
      frame = 0;
      const answer = written;
      change(name, () => ({ answer, seconds }));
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
          on(event, data) {
            if (event === "step") hasAlerts ||= isAlerts(data);
            if (event === "step" || event === "read")
              change(name, ({ steps }) => ({
                steps: stepsAfter(steps, event, data),
              }));
            else if (event === "chart") {
              arrive();
              change(name, ({ charts = [] }) => ({
                charts: [...charts, data],
                seconds,
              }));
            } else if (event === "next")
              change(name, () => ({ next: data.questions }));
            else if (event === "text" || event === "reset") {
              written = event === "text" ? written + (data.text ?? "") : "";
              arrive();
              frame ||= requestAnimationFrame(draw);
            }
          },
        },
      );
      cancelAnimationFrame(frame);
      if (end.data.kept) keep();
      close(name, {
        answer: written,
        seconds,
        ...(end.name === "done"
          ? { stop: end.data.stop }
          : { error: end.data, answer: "", charts: undefined }),
      });
      const { used, resetsOn } = end.data;
      if (resetsOn) {
        pendingQuota.current = null;
        setQuota((was) => ({ ...was, used, resetsOn }));
      }
    } catch (error) {
      cancelAnimationFrame(frame);
      if (controller.signal.aborted) {
        // Kept up to here, as a whole answer is.
        if (written.trim()) keep();
        close(name, { answer: written, stop: "stopped" });
        readQuota();
      } else if (
        ["QUOTA_REACHED", "LEVEL_REQUIRED"].includes(error.code) ||
        error.status === 401
      ) {
        // Not asked: the question goes back to its field.
        if (shown.current === name && !before.length) shown.current = null;
        setTurns(before);
        setText(question);
        pendingQuota.current = null;
        if (error.status === 401) refreshSession({ force: true });
        else if (error.code === "LEVEL_REQUIRED") setQuota({ level: 1 });
        else setQuota({ ...error.details, used: 100 });
      } else if (error.code === "COUNTRY_CLOSED")
        // A VPN went off since the page was opened: its address now says where Agon is closed.
        window.location.reload();
      else
        close(name, {
          error: { retry: error.retry },
          answer: "",
          charts: undefined,
        });
    } finally {
      running.current = null;
      if (hasAlerts) fetchAlerts().then((held) => held && setWatched(held));
    }
  }

  /** A new conversation, at its own address. */
  function begin(how) {
    shown.current = null;
    running.current?.abort();
    setIsListOpen(false);
    setIsMissing(false);
    setOpening(null);
    setId(null);
    setTurns([]);
    goTo(ASSISTANT_PATH, how);
    field.current?.focus();
  }
  /** The past conversation of this address: what this tab has of it at once, then what the account has. */
  async function open(name) {
    shown.current = name;
    running.current?.abort();
    const { id, turns } = heldConversation();
    const held = id === name ? turns : [];
    const show = (turns) => {
      setTurns(turns);
      setOpening(turns.length ? null : "wait");
    };
    hasAsked.current = true;
    setIsListOpen(false);
    setIsMissing(false);
    setId(name);
    show(held);
    try {
      const kept = await call("POST", "/conversations/open", {
        body: { id: name },
      });
      // Another one was chosen meanwhile, or a question asked.
      if (shown.current !== name || running.current) return;
      if (kept.turns.length <= held.length) return;
      show(kept.turns);
      holdConversation(name, kept.turns);
    } catch (error) {
      if (shown.current !== name) return;
      if (error.status === 404) {
        // Deleted from another window, or another account's.
        setList((all) => all.filter((one) => one.id !== name));
        begin("replaceState");
        setIsMissing(true);
      } else if (!held.length) setOpening("failed");
    }
  }
  async function remove(name) {
    const before = list;
    setHasFailed(false);
    setList(list.filter((one) => one.id !== name));
    try {
      await call("POST", "/conversations/delete", { body: { id: name } });
      if (name === id) {
        holdConversation(null, []);
        begin("replaceState");
      }
    } catch {
      setList(before);
      setHasFailed(true);
    }
  }

  async function stopAlert(name) {
    const before = watched;
    setHasFailed(false);
    setWatched({
      ...before,
      alerts: before.alerts.filter((one) => one.id !== name),
    });
    try {
      await call("POST", "/alerts/delete", { body: { id: name } });
    } catch {
      setWatched(before);
      setHasFailed(true);
    }
  }

  const say = (key, values) => translate(copy, key, values, lang);
  const { level, used, resetsOn } = quota ?? {};
  const spent = used >= 100;
  // A streamed settlement reports usage without the plan. Unknown is
  // still allowed to ask, subject to the server's decision on every turn.
  const isOffered =
    status === "signed-out" || (level != null && level < ASSISTANT_LEVEL);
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
  const isEmpty = turns.length === 0 && !opening;
  const hasList = list.length > 0 || watched?.alerts.length > 0;
  const past = (
    <Conversations
      copy={copy}
      list={list}
      watched={watched}
      current={id}
      isBusy={isRunning}
      hasFailed={hasFailed}
      onFresh={() => begin()}
      onOpen={(name) => goTo(conversationPath(name))}
      onDelete={remove}
      onStop={stopAlert}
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
                  onClick={() => begin()}
                >
                  <Plus />
                  <span>{copy.fresh}</span>
                </button>
              )}
            </div>
          )}
        </header>
        {isMissing && (
          <p className={s.note} role="alert">
            {copy.missing}
          </p>
        )}
        {opening && (
          <div className={s.opening}>
            {opening === "wait" ? (
              <DotLoader orbit />
            ) : (
              <p className={s.note} role="alert">
                {t("errors.loadFailed")}
                <button
                  type="button"
                  className={s.pill}
                  onClick={() => open(at)}
                >
                  {t("errors.retry")}
                </button>
              </p>
            )}
          </div>
        )}
        {turns.length > 0 && (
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
                onAsk={
                  index === turns.length - 1 &&
                  !isRunning &&
                  !spent &&
                  !isOffered
                    ? ask
                    : null
                }
              />
            ))}
          </div>
        )}
        <p className="sr-only" role="status">
          {turns.length > 0 && !isRunning && !turns.at(-1).error && copy.ready}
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
              {paywallMode() && level != null && level < LEVELS.pro && (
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
                  if (!isRunning && !opening) ask(text);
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
                  !isRunning &&
                  (!text.trim() || status !== "signed-in" || Boolean(opening))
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
