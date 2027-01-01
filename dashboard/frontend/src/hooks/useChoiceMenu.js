"use client";
import { useEffect, useRef, useState } from "react";

/** A radio menu for a single choice (country or language). */
export function useChoiceMenu(onChoose) {
  const [open, setOpen] = useState(false);
  const root = useRef(null);
  const button = useRef(null);
  const panel = useRef(null);

  useEffect(() => {
    if (!open) return undefined;
    panel.current
      ?.querySelector('[aria-checked="true"]')
      ?.scrollIntoView({ block: "nearest" });
    const onPointer = (event) => {
      if (!root.current?.contains(event.target)) setOpen(false);
    };
    const onKey = (event) => {
      if (event.key !== "Escape") return;
      // Inside the preferences dialog, Escape closes the menu only, not the dialog.
      event.preventDefault();
      setOpen(false);
      button.current?.focus();
    };
    document.addEventListener("pointerdown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const toggle = () => setOpen((value) => !value);
  const choose = (code) => {
    setOpen(false);
    onChoose(code);
  };
  return { open, root, button, panel, toggle, choose };
}
