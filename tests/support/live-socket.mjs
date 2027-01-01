// The live client pools connections by WebSocket constructor. Each test gets its own pool.
export function recordingSockets(readyState = 1) {
  const sockets = [];
  class Socket {
    constructor(url, protocols) {
      Object.assign(this, { url, protocols, sent: [], readyState, closed: false });
      sockets.push(this);
    }
    send(text) {
      this.sent.push(JSON.parse(text));
    }
    close() {
      this.closed = true;
      this.readyState = 3;
    }
    says(message) {
      this.onmessage({ data: JSON.stringify(message) });
    }
  }
  return { sockets, Socket };
}
