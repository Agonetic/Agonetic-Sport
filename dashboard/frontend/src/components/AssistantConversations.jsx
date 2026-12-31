"use client";
// The past conversations beside the assistant (AssistantChat.jsx): a column on a computer, a panel on a phone. One is
// opened by its first question, and deleted in two steps, in its own line.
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

/** `list`: the last one used first; `current`: the one on the page; `isBusy`: an answer is being written. */
export function Conversations({
  copy,
  list,
  current,
  isBusy,
  hasFailed,
  onFresh,
  onOpen,
  onDelete,
}) {
  const { t, locale } = useI18n();
  const [leaving, setLeaving] = useState(null);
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
      {groupsOf(list, new Date(), locale).map(({ name, items }) => (
        <section key={name}>
          <h2>{name}</h2>
          <ul>
            {items.map(({ id, title }) =>
              id === leaving ? (
                <li key={id} data-leaving="">
                  <button
                    type="button"
                    autoFocus
                    onClick={() => {
                      setLeaving(null);
                      onDelete(id);
                    }}
                  >
                    {copy.remove}
                  </button>
                  <button type="button" onClick={() => setLeaving(null)}>
                    {t("ui.cancel")}
                  </button>
                </li>
              ) : (
                <li key={id}>
                  <button
                    type="button"
                    title={title}
                    aria-current={id === current || undefined}
                    disabled={isBusy}
                    onClick={() => onOpen(id)}
                  >
                    {title}
                  </button>
                  <button
                    type="button"
                    className={s.bin}
                    aria-label={`${copy.remove} : ${title}`}
                    disabled={isBusy}
                    onClick={() => setLeaving(id)}
                  >
                    <svg viewBox="0 0 20 20" aria-hidden="true">
                      <path d="M4 5.5h12M8 5.5v-2h4v2M5.5 5.5l.7 11h7.6l.7-11M8.5 8.5v5M11.5 8.5v5" />
                    </svg>
                  </button>
                </li>
              ),
            )}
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
