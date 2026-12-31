import React from "react";
import styles from "./DotLoader.module.css";

// The site's only moving waiting sign, from Dot Matrix (dotmatrix.zzzzshawn.cloud; their notice is in the CSS):
// "Core Spiral" beside a text or in a button, "Twin Orbit" (`orbit`) for a whole page. Each dot's rank on the inward
// spiral, line by line; the CSS makes both movements of it.
const SPIRAL = [
  0, 1, 2, 3, 4, 15, 16, 17, 18, 5, 14, 23, 24, 19, 6, 13, 22, 21, 20, 7, 12,
  11, 10, 9, 8,
];

/** The sign, and the words of the wait beside it (`children`). It says nothing by itself: the words are the status. */
export default function DotLoader({ orbit, className = "", children }) {
  const dots = (
    <span
      className={`${styles.dots} ${orbit ? styles.orbit : ""} ${className}`}
      aria-hidden="true"
    >
      {SPIRAL.map((rank) => (
        <i key={rank} style={{ "--rank": rank }} />
      ))}
    </span>
  );
  return children ? (
    <span className={styles.line}>
      {dots}
      <span>{children}</span>
    </span>
  ) : (
    dots
  );
}
