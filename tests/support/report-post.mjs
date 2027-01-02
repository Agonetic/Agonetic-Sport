// Exercise a Next report route in-process, with a fresh request and local log capture.
export function reportPost(route, pathname, contentType, logMethod) {
  function post(body, type = contentType, extra = {}) {
    return route.POST(
      new Request(`https://site.test${pathname}`, {
        method: "POST",
        headers: { "Content-Type": type, ...extra },
        body,
      }),
    );
  }

  async function capture(fn) {
    const lines = [];
    const original = console[logMethod];
    console[logMethod] = (...args) => lines.push(args.join(" "));
    try {
      return { result: await fn(), lines };
    } finally {
      console[logMethod] = original;
    }
  }

  return { post, capture };
}
