import Link from "next/link";
import React, { Suspense } from "react";
import {
  PlayerDialog,
  Comparison,
  useFootball,
} from "../hooks/FootballContext.jsx";
import { useResearch } from "../hooks/ResearchContext.jsx";
import SiteHeader from "./SiteHeader.jsx";
import SiteFooter from "./SiteFooter.jsx";
import TabBar from "./TabBar.jsx";
import { SectionSegments } from "./SiteNavigation.jsx";
import PageWorkspace from "./PageWorkspace.jsx";
import { usePageThere } from "./PageDraw.jsx";
import NavigationPrefetch from "./NavigationPrefetch.jsx";
import { useI18n } from "../i18n/I18nProvider.jsx";

export default function Layout({
  path,
  title,
  showTitle = false,
  hideHeading = false,
  actions,
  className = "",
  subnav,
  performanceComparison = true,
  loader,
  children,
}) {
  usePageThere();
  const f = useFootball();
  const { t } = useI18n();
  const research = useResearch();
  const showComparison =
    performanceComparison &&
    (f.comparing || f.comparison.length > 0) &&
    (!(
      path === "/joueurs/" &&
      research?.data.comparison.length &&
      research.comparisonKind === "players"
    ) ||
      f.comparing);
  return (
    <>
      <NavigationPrefetch />
      <Link prefetch={false} className="skip-link" href="#main">
        {t("common.skipToContent")}
      </Link>
      <div className="app-shell">
        <SiteHeader path={path} href={f.navigationHref || f.href} />
        <PageWorkspace key={path} className={className} loader={loader}>
          {!hideHeading && !showTitle && <h1 className="sr-only">{title}</h1>}
          <SectionSegments path={path} href={f.navigationHref || f.href} />
          {!hideHeading && (showTitle || actions) && (
            <div className="page-heading">
              {showTitle && <h1 className="page-title">{title}</h1>}
              {actions && <div className="heading-actions">{actions}</div>}
            </div>
          )}
          {subnav}
          {f.notice && (
            <div role="status" className="notice">
              {f.notice}
              <button onClick={() => f.setNotice("")}>{t("ui.close")}</button>
            </div>
          )}
          {children}
        </PageWorkspace>
        <SiteFooter href={f.navigationHref || f.href} path={path} />
        <TabBar href={f.navigationHref || f.href} />
      </div>
      {f.player && (
        <Suspense fallback={null}>
          <PlayerDialog />
        </Suspense>
      )}
      {showComparison && (
        <Suspense fallback={null}>
          <Comparison />
        </Suspense>
      )}
    </>
  );
}
