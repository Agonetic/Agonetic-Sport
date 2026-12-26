"use client";
import Link from "next/link";

const same = (path) => path.replace(/\/+$/, "");

/**
 * A link to another state of the page shown (the calendar's days, weeks and views), which the browser draws from its
 * address: it changes at once. A `Link` alone first asks the server for the page again, the same for every address.
 * To another page, or opened in a new tab, it is a `Link`.
 */
export default function SamePageLink(props) {
  return (
    <Link
      prefetch={false}
      scroll={false}
      {...props}
      onNavigate={(event) => {
        const { pathname, search, href } = window.location;
        const to = new URL(props.href, href);
        if (same(to.pathname) !== same(pathname)) return;
        event.preventDefault();
        if (to.search !== search)
          window.history.pushState(null, "", pathname + to.search);
      }}
    />
  );
}
