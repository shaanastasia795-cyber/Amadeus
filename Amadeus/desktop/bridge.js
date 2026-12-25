// WebView2 desktop transport. Only API calls and live events use the host.
// Textures, scripts, model files and the WAV preview remain same-origin assets.
const host = window.chrome?.webview;
const pending = new Map();
// A reload can race with messages for the previous document.
let nextId = crypto.getRandomValues(new Uint32Array(1))[0] & 0x3fffffff;
let current;
const unavailable = '本机服务未连接，请稍后重试。';
const cancelled = () => new DOMException('操作已取消', 'AbortError');

function decodeWav(base64) {
  if (Uint8Array.fromBase64) return Uint8Array.fromBase64(base64);
  const data = atob(base64);
  const bytes = new Uint8Array(data.length);
  for (let i = 0; i < bytes.length; i++) bytes[i] = data.charCodeAt(i);
  return bytes;
}

export async function request(path, { method = 'GET', body = null, signal } = {}) {
  if (signal?.aborted) throw cancelled();
  if (!current?.connected) throw Error(unavailable);
  if (!path.startsWith('/api/')) throw Error('本机接口路径有误。');
  const id = ++nextId;
  // The first voice request may include model startup as well as synthesis.
  const timeout = path.startsWith('/api/voice') ? 240000 : 30000;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => abort(Error('本机服务响应超时，请稍后重试。')), timeout);
    const onAbort = () => abort(cancelled());

    function finish() {
      if (!pending.delete(id)) return false;
      clearTimeout(timer);
      signal?.removeEventListener('abort', onAbort);
      return true;
    }

    function abort(reason) {
      if (!finish()) return;
      reject(reason);
      try { host.postMessage({type: 'abort', id}); } catch { /* already closed */ }
    }

    function receive({status, body, binary}) {
      if (!finish()) return;
      try {
        if (!Number.isInteger(status) || typeof body !== 'string') throw Error();
        const payload = status === 204 ? null : binary ? decodeWav(body) : body;
        resolve(new Response(payload, {
          status,
          headers: {'Content-Type': binary ? 'audio/wav' : 'application/json; charset=utf-8'},
        }));
      } catch {
        reject(Error('本机服务返回的数据无法读取。'));
      }
    }

    pending.set(id, {abort, receive});
    signal?.addEventListener('abort', onAbort, {once:true});
    try {
      host.postMessage({type: 'request', id, path, method, body});
    } catch {
      finish();
      reject(Error(unavailable));
    }
  });
}

export function connectDesktop({load, ready, event, offline}) {
  current?.close();
  // A child can announce its own startup, or acknowledge a previous UI.
  // Neither means this connection has cleared the previous turn.
  const handshake = ++nextId;
  let closed = false;
  let timer;
  const call = {
    connected: false,
    ready: false,
    send(data) {
      return call.ready && post({type: 'op', data});
    },
    pcm(buffer) {
      if (!call.ready || !buffer.byteLength || buffer.byteLength > 16000) return;
      const bytes = new Uint8Array(buffer);
      post({type: 'pcm', data: btoa(String.fromCharCode(...bytes))});
    },
    close() {
      if (closed) return;
      closed = true;
      call.ready = call.connected = false;
      clearTimeout(timer);
      host?.removeEventListener('message', incoming);
      for (const job of pending.values()) job.abort(cancelled());
      current = null;
    },
  };

  function fail(reason) {
    if (closed) return;
    call.close();
    offline(reason);
  }

  function post(message) {
    try {
      host.postMessage(message);
      return true;
    } catch {
      fail(unavailable);
      return false;
    }
  }

  async function incoming({data}) {
    if (closed || !data) return;
    if (data.type === 'response') {
      pending.get(data.id)?.receive(data);
    } else if (data.type === 'event' && call.ready) {
      event(data.data);
    } else if (data.type === 'disconnected') {
      fail(data.detail || unavailable);
    } else if (data.type === 'ready' && data.id === handshake && !call.connected) {
      clearTimeout(timer);
      call.connected = true;
      try {
        // Load settings and transcript before accepting the first utterance.
        await load();
        if (closed) return;
        call.ready = true;
        ready();
      } catch (e) {
        fail(e.message || unavailable);
      }
    }
  }

  current = call;
  host?.addEventListener('message', incoming);
  // Defer the handshake so the caller has stored the new session first.
  queueMicrotask(() => {
    if (closed) return;
    if (!host) return fail('请从 Amadeus 桌面应用打开此界面。');
    timer = setTimeout(() => fail('本机服务启动超时，正在重试。'), 30000);
    post({type: 'reset', id: handshake});
  });
  return call;
}
