"use client";
import LoadingPage from "../../../../src/components/LoadingPage.jsx";
import { usePageWait } from "../../../../src/components/PageDraw.jsx";
import { useFootball } from "../../../../src/hooks/FootballContext.jsx";

const plainHref = (page) => page;
export default function Loading() {
  const f = useFootball();
  usePageWait();
  return <LoadingPage href={f?.navigationHref || f?.href || plainHref} />;
}
