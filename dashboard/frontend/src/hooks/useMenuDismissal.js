"use client";
import { useEffect, useEffectEvent } from "react";

/** Only Escape returns focus. A nested menu can consume it before the dialog handles it. */
export function useMenuDismissal(open, root, close, consumeEscape = false) {
  const dismiss = useEffectEvent(close);
  useEffect(() => {
    if (!open) return undefined;
    const onPointer = (event) => {
      if (!root.current?.contains(event.target)) dismiss();
    };
    const onKey = (event) => {
      if (event.key !== "Escape") return;
      if (consumeEscape) event.preventDefault();
      dismiss(true);
    };
    document.addEventListener("pointerdown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [open, root, consumeEscape]);
}
