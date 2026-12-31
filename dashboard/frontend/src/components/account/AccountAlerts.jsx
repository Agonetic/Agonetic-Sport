"use client";
// What the reader asked Agon to watch, in « Paramètres », Assistants: where the e-mails of the alerts lead, open even
// where Agon is not. Each is deleted in two steps. Beside Agon, the same list: AssistantConversations.jsx.
import { useEffect, useState } from "react";
import { useI18n } from "../../i18n/I18nProvider.jsx";
import { useTools } from "../../i18n/tools.js";
import { accountApi } from "../../services/account-state.js";
import { newsOf } from "../../services/assistant-conversations.js";

const call = (...request) => accountApi().call(...request);

export default function AccountAlerts() {
  const { t, locale } = useI18n();
  const { tl, ready } = useTools();
  const [held, setHeld] = useState(null);
  const [failed, setFailed] = useState("");
  const [leaving, setLeaving] = useState(null);
  const [isBusy, setIsBusy] = useState(false);

  const read = () =>
    call("GET", "/alerts").then(
      (answer) => {
        setHeld(answer);
        setFailed("");
      },
      // A server older than this page has no alerts to list.
      (error) => error.status !== 404 && setFailed("read"),
    );
  useEffect(() => {
    read();
  }, []);
  async function remove(id) {
    setIsBusy(true);
    setFailed("");
    try {
      await call("POST", "/alerts/delete", { body: { id } });
      setLeaving(null);
      await read();
    } catch {
      setFailed("write");
    }
    setIsBusy(false);
  }

  if (!ready) return null;
  const copy = { quiet: tl("agon.quiet"), paused: tl("agon.paused") };
  return (
    <>
      {held?.alerts.map(({ id, title, last }) => (
        <div className="settings-row" key={id}>
          <div className="settings-text">
            <b>{title}</b>
            <small>
              {tl("agon.alert")} ·{" "}
              {newsOf({ last, isPaused: !held.max }, copy, locale)}
            </small>
          </div>
          {leaving === id && (
            <button
              type="button"
              className="account-btn-ghost"
              onClick={() => setLeaving(null)}
            >
              {t("account.cancel")}
            </button>
          )}
          <button
            type="button"
            className={
              leaving === id
                ? "account-btn-danger-outline"
                : "account-btn-outline"
            }
            aria-label={`${tl("agon.delete")} : ${title}`}
            disabled={isBusy}
            onClick={() => (leaving === id ? remove(id) : setLeaving(id))}
          >
            {tl("agon.delete")}
          </button>
        </div>
      ))}
      {failed && (
        <div className="settings-row settings-end">
          <p className="account-error" role="alert">
            {tl("agon.failed")}
          </p>
          {failed === "read" && (
            <button
              type="button"
              className="account-btn-outline"
              onClick={read}
            >
              {t("errors.retry")}
            </button>
          )}
        </div>
      )}
    </>
  );
}
