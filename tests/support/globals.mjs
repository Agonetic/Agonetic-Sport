function capture(names) {
  const saved = names.map((name) => [name, Object.getOwnPropertyDescriptor(globalThis, name)]);
  return () => {
    for (const [name, descriptor] of saved)
      if (descriptor) Object.defineProperty(globalThis, name, descriptor);
      else delete globalThis[name];
  };
}

/** Restore after unmount, including when a renderer fails to start. */
export function installGlobals(values) {
  const restore = capture(Object.keys(values));
  try {
    Object.assign(globalThis, values);
    return restore;
  } catch (error) {
    restore();
    throw error;
  }
}

/** A read-only browser property such as navigator can be changed several times by one test. */
export function replaceGlobal(t, name, options) {
  t.after(capture([name]));
  return (value) => Object.defineProperty(globalThis, name, { value, configurable: true, ...options });
}
