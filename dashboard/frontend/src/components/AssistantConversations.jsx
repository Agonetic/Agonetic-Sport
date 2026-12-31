"use client";
// Beside the assistant (AssistantChat.jsx), a column on a computer and a panel on a phone: the alerts it keeps for the
// reader, then the past conversations. One is opened by its first question; both are deleted in two steps, in their own line.
import { useLayoutEffect, useRef, useState } from "react";
import { useI18n } from "../i18n/I18nProvider.jsx";
import { groupsOf } from "../services/assistant-conversations.js";
import { dialogOpener } from "../services/dialog-opener.js";
import s from "./AssistantConversations.module.css";

export function Plus() {
  return (
    <svg viewBox="0 0 20 20" aria-hidden="true">
      <path d="M10 4v12M4 10h12" />
    </svg>
  );
}

/** The alerts shown before « Voir plus ». */
const ALERTS_SHOWN = 4;

/** One line and its bin, which asks before it deletes. */
function Line({ title, copy, isBusy, onDelete, children }) {
  const { t } = useI18n();
  const [isLeaving, setIsLeaving] = useState(false);
  if (isLeaving)
    return (
      <li data-leaving="">
        <button
          type="button"
          autoFocus
          onClick={() => {
            setIsLeaving(false);
            onDelete();
          }}
        >
          {copy.remove}
        </button>
        <button type="button" onClick={() => setIsLeaving(false)}>
          {t("ui.cancel")}
        </button>
      </li>
    );
  return (
    <li>
      {children}
      <button
        type="button"
        className={s.bin}
        aria-label={`${copy.remove} : ${title}`}
        disabled={isBusy}
        onClick={() => setIsLeaving(true)}
      >
        <svg viewBox="0 0 20 20" aria-hidden="true">
          <path d="M4 5.5h12M8 5.5v-2h4v2M5.5 5.5l.7 11h7.6l.7-11M8.5 8.5v5M11.5 8.5v5" />
        </svg>
      </button>
    </li>
  );
}

/** What Agon watches for the reader, and whom it found last. `isPaused`: the plan has no alerts any more. */
function Alerts({ copy, alerts, isPaused, isBusy, onDelete }) {
  const { locale } = useI18n();
  const [isWhole, setIsWhole] = useState(false);
  const day = new Intl.DateTimeFormat(locale, {
    day: "numeric",
    month: "short",
  });
  return (
    <section className={s.alerts}>
      <h2>{copy.alerts}</h2>
      <ul>
        {alerts
          .slice(0, isWhole ? undefined : ALERTS_SHOWN)
          .map(({ id, title, last }) => (
            <Line
              key={id}
              title={title}
              copy={copy}
              isBusy={isBusy}
              onDelete={() => onDelete(id)}
            >
              <p title={title}>
                {title}
                <small>
                  {isPaused
                    ? copy.paused
                    : last
                      ? `${day.format(new Date(last.at))} · ${last.names.join(", ")}`
                      : copy.quiet}
                </small>
              </p>
            </Line>
          ))}
      </ul>
      {!isWhole && alerts.length > ALERTS_SHOWN && (
        <button
          type="button"
          className={s.more}
          onClick={() => setIsWhole(true)}
        >
          {copy.chart.more}
        </button>
      )}
    </section>
  );
}

/** `list`: the last one used first; `current`: the one on the page; `isBusy`: an answer is being written; `watched`:
 * the account's alerts, as it lists them ({ max, alerts }). */
export function Conversations({
  copy,
  list,
  watched,
  current,
  isBusy,
  hasFailed,
  onFresh,
  onOpen,
  onDelete,
  onStop,
}) {
  const { t, locale } = useI18n();
  return (
    <div className={s.list}>
      <button
        type="button"
        className={s.fresh}
        disabled={isBusy}
        onClick={onFresh}
      >
        <Plus />
        {copy.fresh}
      </button>
      {hasFailed && <p role="alert">{t("errors.loadFailed")}</p>}
      {watched?.alerts.length > 0 && (
        <Alerts
          copy={copy}
          alerts={watched.alerts}
          isPaused={!watched.max}
          isBusy={isBusy}
          onDelete={onStop}
        />
      )}
      {groupsOf(list, new Date(), locale).map(({ name, items }) => (
        <section key={name}>
          <h2>{name}</h2>
          <ul>
            {items.map(({ id, title }) => (
              <Line
                key={id}
                title={title}
                copy={copy}
                isBusy={isBusy}
                onDelete={() => onDelete(id)}
              >
                <button
                  type="button"
                  title={title}
                  aria-current={id === current || undefined}
                  disabled={isBusy}
                  onClick={() => onOpen(id)}
                >
                  {title}
                </button>
              </Line>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}

/** The same list over the page, on a narrow screen: closed by its cross, the page beside it or Escape. */
export function ConversationsPanel({ label, onClose, children }) {
  const { t } = useI18n();
  const box = useRef(null);
  // A layout effect: closed while still in the page, the dialog gives the focus back by itself.
  useLayoutEffect(() => {
    const dialog = box.current;
    dialogOpener();
    dialog.showModal();
    return () => dialog.close();
  }, []);
  return (
    <dialog
      ref={box}
      className={s.panel}
      aria-label={label}
      onCancel={onClose}
      onClick={(event) => event.target === event.currentTarget && onClose()}
    >
      <div>
        <header>
          <strong>{label}</strong>
          <button type="button" aria-label={t("ui.close")} onClick={onClose}>
            <svg viewBox="0 0 20 20" aria-hidden="true">
              <path d="m5 5 10 10M15 5 5 15" />
            </svg>
          </button>
        </header>
        {children}
      </div>
    </dialog>
  );
}
