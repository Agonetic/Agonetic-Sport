"use client";
// Copies a text, and says so.
import { useState } from "react";

export default function CopyButton({ text, label, done, className }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      type="button"
      className={className}
      data-no-early-tap=""
      onClick={() =>
        navigator.clipboard?.writeText(text).then(
          () => setCopied(true),
          () => {},
        )
      }
    >
      <span role="status">{copied ? done : label}</span>
    </button>
  );
}
