"use client";
// The audience and speed measurement waits for the visitor's « Accepter » in Europe (src/services/consent.js).
// Mounted once by app/layout.jsx in place of <Analytics /> and <SpeedInsights />. The server's HTML never holds the
// banner: it shows only once the browser knows it must ask and finds no valid choice.
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useI18n } from "../i18n/I18nProvider.jsx";
import { publicPathname } from "../services/route-data.js";
import {
  CONSENT_OPEN_EVENT,
  CONSENT_REGION_PATH,
  PRIVACY_HREF,
  readConsent,
  readConsentRegion,
  setMeasurementGranted,
  writeConsent,
  writeConsentRegion,
} from "../services/consent.js";

// Read by both tools at every send: a refusal in this page stops what their scripts would still send.
let granted = false;
/** The time the chosen side is shown before the bar leaves. */
const SHOWN_MS = 320;
/** Its distance to the screen's edge (consent.css). */
const EDGE = 20;
const keepIfGranted = (event) => (granted ? event : null);

// Do not ship either client until it is allowed. A late module cannot mount
// after withdrawal and a missing optional chunk must not interrupt the page.
function Measurement() {
  const [Tools, setTools] = useState(null);
  useEffect(() => {
    let current = true;
    import("./MeasurementTools.jsx").then(
      (module) => {
        if (current) setTools(() => module.default);
      },
      () => {},
    );
    return () => {
      current = false;
    };
  }, []);
  return Tools ? <Tools beforeSend={keepIfGranted} /> : null;
}

export default function Consent() {
  const { t } = useI18n();
  // pending: not known yet (nothing loads); ask: no valid choice where one is needed; settled: measurement on or off.
  const [state, setState] = useState({
    phase: "pending",
    measurement: false,
  });
  const [reopened, setReopened] = useState(false);
  const [dismissedOn, setDismissedOn] = useState(null);
  // The side just chosen, until the bar leaves; the measurement does not wait for it.
  const [leaving, setLeaving] = useState(false);
  const asker = useRef(null);
  const chosen = useRef(false);
  const pathname = publicPathname(usePathname());
  const card = useRef(null);

  const settle = (measurement) => {
    granted = measurement;
    setMeasurementGranted(measurement);
    setState({ phase: "settled", measurement });
  };

  useEffect(() => {
    const saved = readConsent();
    if (saved) return settle(saved.measurement);
    const cachedRegion = readConsentRegion();
    if (cachedRegion === "none") return settle(true);
    if (cachedRegion === "required") {
      setState({ phase: "ask", measurement: false });
      return undefined;
    }
    const controller = new AbortController();
    fetch(CONSENT_REGION_PATH, { cache: "no-store", signal: controller.signal })
      .then((response) => (response.ok ? response.json() : null))
      .then((body) => {
        if (controller.signal.aborted || chosen.current) return;
        const decision = body?.consent === "none" ? "none" : "required";
        if (body?.consent === "none" || body?.consent === "required") {
          writeConsentRegion(decision);
        }
        if (decision === "none") settle(true);
        else setState({ phase: "ask", measurement: false });
      })
      .catch(() => {
        if (!controller.signal.aborted && !chosen.current)
          setState({ phase: "ask", measurement: false });
      });
    return () => controller.abort();
  }, []);

  useEffect(() => {
    const reopen = () => {
      asker.current = document.activeElement;
      setReopened(true);
      setDismissedOn(null);
    };
    window.addEventListener(CONSENT_OPEN_EVENT, reopen);
    return () => window.removeEventListener(CONSENT_OPEN_EVENT, reopen);
  }, []);

  // Closed without a choice (Escape): no consent, and the banner returns on the next page.
  const shown =
    (reopened || state.phase === "ask" || leaving) && dismissedOn !== pathname;

  // Closed by the keyboard or after a choice: the footer's button that opened it takes the focus back.
  const giveBack = () => {
    asker.current?.focus?.({ preventScroll: true });
    asker.current = null;
  };

  // While open, the page can scroll its last lines clear of the bar, and the bar stays above the footer it was
  // opened from; nothing above them moves.
  useLayoutEffect(() => {
    const root = document.documentElement;
    if (!shown || !card.current) return;
    // A height on the document root invalidates styles throughout the page
    // even for a non-inherited property. Start at its first consumer instead.
    const page = document.body;
    const banner = card.current;
    const phone = window.matchMedia("(max-width: 640px)");
    const measure = () => {
      // On phones the banner stays above the tabs even at the bottom.
      const footer = phone.matches
        ? null
        : document.querySelector(".site-footer")?.getBoundingClientRect();
      const height = banner.offsetHeight,
        room = window.innerHeight - height - EDGE;
      // Above the footer when it would cover it, and never off the screen: a page still empty has its footer high up.
      const lift =
        footer?.bottom > room
          ? Math.min(window.innerHeight - footer.top, room - EDGE)
          : 0;
      page.style.setProperty("--consent-h", `${height}px`);
      banner.style.setProperty(
        "--consent-up",
        `${Math.max(0, Math.round(lift))}px`,
      );
    };
    const onScroll = () => {
      if (!phone.matches) measure();
    };
    root.dataset.consent = "open";
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", measure);
    const observer =
      typeof ResizeObserver === "function" ? new ResizeObserver(measure) : null;
    // The first observation runs after layout, before the banner is painted.
    if (observer) observer.observe(card.current);
    else measure();
    // The page may still be filling: the footer moves without a scroll.
    observer?.observe(page);
    return () => {
      observer?.disconnect();
      window.removeEventListener("scroll", onScroll);
      window.removeEventListener("resize", measure);
      delete root.dataset.consent;
      page.style.removeProperty("--consent-h");
      banner.style.removeProperty("--consent-up");
    };
  }, [shown]);

  const choose = (measurement) => {
    if (leaving) return;
    // A choice from the footer wins over a region read still in flight,
    // including when the browser will not persist that choice.
    chosen.current = true;
    writeConsent(measurement);
    settle(measurement);
    setLeaving(true);
    window.setTimeout(() => {
      setLeaving(false);
      setReopened(false);
      giveBack();
    }, SHOWN_MS);
  };
  const current =
    (reopened || leaving) && state.phase === "settled"
      ? state.measurement
      : null;

  return (
    <>
      <div className="consent-live" aria-live="polite">
        {shown && (
          <section
            ref={card}
            className="consent"
            data-leaving={leaving || undefined}
            aria-label={t("consent.title")}
            onKeyDown={(event) => {
              if (event.key === "Escape") {
                setReopened(false);
                setDismissedOn(pathname);
                giveBack();
              }
            }}
          >
            <p className="consent-text">
              <span className="consent-body">{t("consent.body")}</span>
              <span className="consent-short">{t("consent.short")}</span>{" "}
              <Link href={PRIVACY_HREF} prefetch={false}>
                {t("consent.privacy")}
              </Link>
            </p>
            <div
              className="consent-actions"
              role="group"
              aria-label={t("consent.title")}
              data-choice={current == null ? undefined : String(current)}
            >
              {[false, true].map((value) => (
                <button
                  key={String(value)}
                  type="button"
                  className="consent-button"
                  aria-pressed={current == null ? undefined : current === value}
                  onClick={() => choose(value)}
                >
                  {t(value ? "consent.accept" : "consent.refuse")}
                </button>
              ))}
            </div>
          </section>
        )}
      </div>
      {state.phase === "settled" && state.measurement && <Measurement />}
    </>
  );
}
