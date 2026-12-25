// Only the desktop payload contains bridge.js. Never request it on the web.
export const isDesktop = Boolean(globalThis.window?.chrome?.webview);
const bridge = isDesktop ? await import('./bridge.js') : null;

export function request(path, options = {}) {
  if (bridge) return bridge.request(path, options);
  if (!path.startsWith('/api/')) throw Error('本机接口路径有误。');
  return fetch(path, {
    ...options,
    headers: {'X-Amadeus': '1', 'Content-Type': 'application/json'},
  });
}

export function notifyProactive() {
  if (isDesktop) window.chrome.webview.postMessage('amadeus-proactive');
}

export function connect(handlers) {
  if (bridge) return bridge.connectDesktop(handlers);
  const {load, ready, event, offline} = handlers;
  const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
  const ws = new WebSocket(protocol + '//' + location.host + '/ws');
  let loaded = false, closed = false;
  const call = {
    get ready() { return !closed && loaded && ws.readyState === 1; },
    send(data) {
      if (!call.ready) return false;
      ws.send(JSON.stringify(data));
      return true;
    },
    pcm(buffer) {
      if (call.ready && ws.bufferedAmount < 64000) ws.send(buffer);
    },
    close() {
      closed = true;
      ws.close();
    },
  };
  ws.onopen = async () => {
    try {
      await load();
      loaded = true;
      if (call.ready) ready();
    } catch (error) {
      if (closed) return;
      call.close();
      offline(error.message);
    }
  };
  ws.onmessage = message => {
    if (call.ready) event(JSON.parse(message.data));
  };
  ws.onclose = () => {
    if (closed) return;
    closed = true;
    offline();
  };
  return call;
}
