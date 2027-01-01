// Emit from a snapshot so listeners may unsubscribe or register during a reconnect.
export function eventTarget(makeEvent) {
  const listeners = new Map();
  return {
    addEventListener(name, listener) {
      if (!listeners.has(name)) listeners.set(name, new Set());
      listeners.get(name).add(listener);
    },
    removeEventListener(name, listener) {
      listeners.get(name)?.delete(listener);
    },
    emit(name, ...args) {
      for (const listener of [...(listeners.get(name) || [])]) {
        if (makeEvent) listener(makeEvent(name));
        else listener(...args);
      }
    },
    listenerCount(name) {
      return listeners.get(name)?.size || 0;
    },
  };
}

// A real React root that renders null needs a document and a container, without layout or paint.
export function createDomHost(makeEvent) {
  const doc = {
    ...eventTarget(makeEvent),
    nodeType: 9,
    activeElement: null,
    visibilityState: "visible",
  };
  doc.createElement = (name) => ({
    ...eventTarget(makeEvent),
    nodeType: 1,
    nodeName: name.toUpperCase(),
    tagName: name.toUpperCase(),
    ownerDocument: doc,
    namespaceURI: "http://www.w3.org/1999/xhtml",
    style: {},
    dataset: {},
    textContent: "",
    firstChild: null,
    setAttribute() {},
    removeAttribute() {},
    getRootNode: () => doc,
  });
  doc.documentElement = doc.createElement("html");
  doc.body = doc.createElement("body");
  const view = {
    ...eventTarget(makeEvent),
    document: doc,
    HTMLIFrameElement: class {},
    HTMLElement: class {},
  };
  doc.defaultView = view;
  return { doc, view };
}
