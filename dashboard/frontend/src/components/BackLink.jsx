"use client";
import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { useBackLink } from "../services/back-navigation.js";
import { publicPathname } from "../services/route-data.js";
import { useI18n } from "../i18n/I18nProvider.jsx";

/**
 * A « ← » button: back to the page the visitor came from in this tab, named
 * after it. With no earlier page of the site (direct entry, new tab), it keeps
 * its fixed destination: `href`, or `onFallback` for an in-page action. The
 * server render and modified clicks (new tab, new window) always use `href`.
 */
export default function BackLink({
  href,
  onFallback,
  label,
  prefix = "← ",
  className,
  ...rest
}) {
  const { t } = useI18n();
  const pathname = publicPathname(usePathname());
  const search = useSearchParams().toString();
  const {
    previous,
    label: previousLabel,
    onClick,
  } = useBackLink(pathname, t, {
    search,
    onFallback(event) {
      if (!onFallback) return;
      event.preventDefault();
      onFallback();
    },
  });
  const content = (
    <>
      {prefix}
      {previousLabel || label}
    </>
  );
  if (!href)
    return (
      <button
        type="button"
        className={className}
        onClick={onClick}
        data-back={previous ? "history" : "fixed"}
        {...rest}
      >
        {content}
      </button>
    );
  return (
    <Link
      prefetch={false}
      href={href}
      className={className}
      onClick={onClick}
      data-back={previous ? "history" : "fixed"}
      {...rest}
    >
      {content}
    </Link>
  );
}
