"use client";
// Safari on an iPhone moves the page for the field one taps, but not when it offers the saved passwords: the keyboard then
// covers that field (a page without any of our code does the same, 28 December 2026).
import { useEffect } from "react";

/** Keeps the field of `form` (a ref) that has the focus above the keyboard. */
export function useFieldInSight(form) {
  useEffect(() => {
    const view = window.visualViewport;
    if (!view) return undefined;
    const reveal = () => {
      const field = document.activeElement;
      // Zoomed in, the visitor moves the page alone.
      if (view.scale > 1.01 || !field?.matches?.("input")) return;
      if (!form.current?.contains(field)) return;
      const { top, bottom } = field.getBoundingClientRect();
      const start = view.offsetTop || 0;
      if (top < start || bottom > start + view.height)
        field.scrollIntoView({ block: "center" });
    };
    view.addEventListener("resize", reveal);
    // Switching fields need not change the height of the keyboard.
    document.addEventListener("focusin", reveal);
    return () => {
      view.removeEventListener("resize", reveal);
      document.removeEventListener("focusin", reveal);
    };
  }, [form]);
}
