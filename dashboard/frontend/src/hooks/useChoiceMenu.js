"use client";
import { useEffect, useRef, useState } from "react";
import { useMenuDismissal } from "./useMenuDismissal.js";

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
  }, [open]);

  const close = (refocus) => {
    setOpen(false);
    if (refocus) button.current?.focus();
  };
  useMenuDismissal(open, root, close, true);

  const toggle = () => setOpen((value) => !value);
  const choose = (code) => {
    setOpen(false);
    onChoose(code);
  };
  return { open, root, button, panel, toggle, choose };
}
