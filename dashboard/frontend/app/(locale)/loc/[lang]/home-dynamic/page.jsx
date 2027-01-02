import { cookies, headers } from "next/headers";
import { prepareHomeBootstrap } from "../../../../../src/server/home-bootstrap.js";
import {
  HOME_STATE_COOKIE,
  decodeHomeState,
} from "../../../../../src/services/home-bootstrap-preferences.js";
import { renderSeededHome } from "../../../../../src/server/home-route.jsx";
import { homeMetadata } from "../../../../../src/server/home-metadata.js";

export async function generateMetadata({ params }) {
  return homeMetadata(params);
}

export default async function HomeDynamicPage({ params, searchParams }) {
  const [resolved, values] = await Promise.all([params, searchParams]);
  const search = new URLSearchParams(
    Object.entries(values || {}).flatMap(([key, value]) =>
      Array.isArray(value) ? value.map((item) => [key, item]) : [[key, value]],
    ),
  );
  const saved = decodeHomeState(
    (await cookies()).get(HOME_STATE_COOKIE)?.value,
  );
  const country =
    (await headers()).get("x-vercel-ip-country")?.toUpperCase() || null;
  return renderSeededHome(resolved?.lang, () =>
    prepareHomeBootstrap(search, saved, undefined, undefined, {
      country: country && !/^(XX|T1)$/.test(country) ? country : null,
    }),
  );
}
