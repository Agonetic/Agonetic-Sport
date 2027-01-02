import { compile } from "./render-component.mjs";

function response(headers, status) {
  const reply = { headers: new Headers(headers) };
  if (status !== undefined) reply.status = status;
  return { ...reply, cookies: { set() {} } };
}

export function routeResponses(answer = response) {
  return {
    redirect: (url, status = 307) => answer({ location: String(url) }, status),
    rewrite: (url) => answer({ "x-middleware-rewrite": String(url) }, 200),
  };
}

// Keep the service bindings explicit in each suite and compile a fresh proxy for each test.
export async function compileProxy(services, { recordCookies = false, nextStatus } = {}) {
  const answer = (headers, status) => {
    const reply = response(headers, status);
    if (!recordCookies) return reply;
    const cookiesSet = [];
    const set = (name, value, options) => cookiesSet.push({ name, value, options });
    return { ...reply, cookiesSet, cookies: { set } };
  };
  const NextResponse = { next: () => answer({}, nextStatus), ...routeResponses(answer) };
  const { proxy } = await compile("../proxy.js", { "next/server": { NextResponse }, ...services });
  return proxy;
}

export function makeReq(url, { headers = {}, cookies = {} } = {}) {
  const nextUrl = new URL(url);
  nextUrl.clone = () => new URL(nextUrl.href);
  return {
    url,
    nextUrl,
    headers: new Headers(headers),
    cookies: { get: (name) => (cookies[name] ? { value: cookies[name] } : undefined) },
  };
}

export function defaultHome() {
  return {
    season: "2026/2027",
    preferences: {
      focus: "europe",
      defaultSeason: "",
      favoriteLeagueIds: [],
      onboardingComplete: false,
      homeCountry: "",
    },
    personalTeams: [],
    personalPlayers: [],
  };
}
