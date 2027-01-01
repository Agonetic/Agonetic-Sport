"use client";
// The legal pages' « Sommaire »: a sticky column on a wide screen, a bar under the header on a phone that
// names the section being read and opens the list. The section in view is marked while scrolling.
import { useEffect, useRef, useState } from "react";
import { ChevronDown } from "lucide-react";
import { useI18n } from "../i18n/I18nProvider.jsx";

export default function LegalToc({ items }) {
  const { t } = useI18n();
  const [active, setActive] = useState(items[0]?.id);
  const [open, setOpen] = useState(false);
  const toggle = useRef(null);
  const list = useRef(null);

  useEffect(() => {
    let frame = 0;
    const measure = () => {
      frame = 0;
      const header =
        document.querySelector(".topbar")?.getBoundingClientRect().bottom ?? 0;
      const line = header + Math.min(160, window.innerHeight * 0.3);
      // The final section may be too short to reach the reading line.
      const atEnd =
        window.scrollY + window.innerHeight >=
        document.documentElement.scrollHeight - 4;
      const current = items.findLast(({ id }) => {
        const heading = document.getElementById(id);
        if (!heading) return false;
        const top = heading.getBoundingClientRect().top;
        return atEnd ? top < window.innerHeight : top <= line;
      });
      setActive(current?.id ?? items[0]?.id);
    };
    const schedule = () => {
      if (!frame) frame = requestAnimationFrame(measure);
    };
    measure();
    window.addEventListener("scroll", schedule, { passive: true });
    window.addEventListener("resize", schedule);
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("scroll", schedule);
      window.removeEventListener("resize", schedule);
    };
  }, [items]);

  useEffect(() => {
    if (!open) return;
    const close = (event) => {
      if (event.key !== "Escape") return;
      if (list.current?.contains(document.activeElement))
        toggle.current?.focus();
      setOpen(false);
    };
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, [open]);

  const current = items.find((item) => item.id === active) || items[0];
  const tocLabel = t("legal.toc");
  return (
    <nav
      className="legal-toc"
      aria-label={tocLabel}
      data-open={open ? "true" : "false"}
    >
      <h2 className="legal-toc-title legal-label">{tocLabel}</h2>
      <button
        ref={toggle}
        type="button"
        className="legal-toc-toggle"
        aria-expanded={open}
        aria-controls="legal-toc-list"
        onClick={() => setOpen((value) => !value)}
      >
        <span className="legal-label">{tocLabel}</span>
        <span className="legal-toc-toggle-current">
          <span className="legal-num">{current?.number}</span>
          <span className="legal-toc-toggle-title">{current?.title}</span>
        </span>
        <ChevronDown size={18} strokeWidth={1.8} aria-hidden="true" />
      </button>
      <ol ref={list} id="legal-toc-list" className="legal-toc-list">
        {items.map((item) => (
          <li key={item.id}>
            <a
              href={`#${item.id}`}
              aria-current={item.id === active ? "true" : undefined}
              onClick={() => setOpen(false)}
            >
              <span className="legal-num">{item.number}</span>
              <span>{item.title}</span>
            </a>
          </li>
        ))}
      </ol>
    </nav>
  );
}
