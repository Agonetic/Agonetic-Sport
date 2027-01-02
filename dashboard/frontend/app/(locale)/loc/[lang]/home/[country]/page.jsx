import {
  homeBudget,
  homesAhead,
} from "../../../../../../src/server/home-ahead.js";
import { prepareHomeBootstrap } from "../../../../../../src/server/home-bootstrap.js";
import { renderSeededHome } from "../../../../../../src/server/home-route.jsx";
import { homeMetadata } from "../../../../../../src/server/home-metadata.js";

// ISR-cached default home shell per (lang, visitor country): zero cookies()/headers() bailout.
export const dynamic = "force-static";
export const revalidate = 120;
export const dynamicParams = true;

const ahead = homesAhead();
export function generateStaticParams({ params }) {
  return ahead(params.lang);
}

export async function generateMetadata({ params }) {
  return homeMetadata(params);
}

export default async function HomeStaticPage({ params }) {
  const resolved = await params;
  const segment = decodeURIComponent(resolved?.country || "");
  const [rawCountry = "", rawFocus = "", rawSeason = ""] = segment.split("~");
  const upperCountry = rawCountry.toUpperCase();
  const country =
    /^[A-Z]{2}$/.test(upperCountry) && !/^(XX|T1)$/.test(upperCountry)
      ? upperCountry
      : null;
  const search = new URLSearchParams();
  if (rawFocus === "europe" || rawFocus === "all")
    search.set("focus", rawFocus);
  if (/^\d{4}-\d{4}$/.test(rawSeason))
    search.set("season", rawSeason.replace("-", "/"));
  return renderSeededHome(
    resolved?.lang,
    () =>
      prepareHomeBootstrap(search, null, undefined, undefined, {
        country,
        timeoutMs: homeBudget(),
      }),
    { firstCardsId: "home-first-cards" },
  );
}
