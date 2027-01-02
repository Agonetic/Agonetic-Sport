import React from "react";

export const line = (width, height, className = "") => (
  <span
    className={`skeleton-line ${className}`.trim()}
    aria-hidden="true"
    style={{ width, height }}
  />
);

const NAME_WIDTHS = ["46%", "38%", "52%", "34%", "44%", "40%", "50%", "36%"];
export const nameLine = (i) => line(NAME_WIDTHS[i % NAME_WIDTHS.length]);
