"""Private JSON-lines child process for the desktop host. No HTTP listener."""

import asyncio
import base64
import json
import re
import sys
from pathlib import Path

import httpx


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import server


def emit(**packet):
    raw = (json.dumps(packet, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    sys.stdout.buffer.write(raw)
    sys.stdout.buffer.flush()


class Events:
    """The send-only WebSocket interface used by server.Call."""

    active = True

    async def send_json(self, data):
        if self.active:
            emit(type="event", data=data)


def error(status, detail):
    return status, json.dumps({"detail": detail}, ensure_ascii=False), False


async def request(client, packet):
    path = packet.get("path")
    method = packet.get("method", "GET")
    body = packet.get("body")
    # Only canonical API route segments. Allow encoded Unicode query strings,
    # but never let URL normalization escape to the asset or file routes.
    if not isinstance(path, str) or not re.fullmatch(
        r"/api/[\w-]+(?:/[\w-]+)*(?:\?[^#\x00-\x1f]*)?", path, flags=re.ASCII
    ):
        return error(403, "仅支持本机 API 路径。")
    if method not in ("GET", "POST", "PUT", "DELETE"):
        return error(405, "不支持此请求方法。")
    if body is not None and not isinstance(body, str):
        return error(400, "请求内容应为 JSON 字符串。")
    response = await client.request(method, path, content=body)
    if response.headers.get("content-type", "").startswith("audio/"):
        return response.status_code, base64.b64encode(response.content).decode("ascii"), True
    if response.status_code >= 500:
        return error(response.status_code, "本地服务处理失败。")
    return response.status_code, response.content.decode("utf-8"), False


class Engine:
    def __init__(self, client):
        self.client = client
        self.call = server.Call(Events())
        self.ordered = asyncio.Lock()
        self.tasks = set()
        self.requests = {}

    async def close(self):
        self.call.ws.active = False
        for job in self.tasks:
            job.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        await self.call.cancel()
        self.requests.clear()

    def schedule(self, packet):
        kind = packet.get("type")
        ident = packet.get("id")
        if kind in ("abort", "request"):
            if type(ident) is not int:
                return
            previous = self.requests.pop(ident, None)
            if previous:
                previous.cancel()
            if kind == "abort":
                return
        job = asyncio.create_task(self.dispatch(packet))
        self.tasks.add(job)
        job.add_done_callback(self.tasks.discard)
        if kind == "request":
            self.requests[ident] = job

    async def respond(self, packet):
        ident = packet["id"]
        try:
            status, body, binary = await request(self.client, packet)
        except Exception as exc:
            # Never put the payload, credentials or conversation in diagnostics.
            print("IPC request:", type(exc).__name__, file=sys.stderr)
            status, body, binary = error(500, "本地请求失败。")
        if self.requests.get(ident) is asyncio.current_task():
            self.requests.pop(ident)
            emit(type="response", id=ident, status=status, body=body, binary=binary)

    async def dispatch(self, packet):
        kind = packet.get("type")
        data = packet.get("data")
        # Keep stop, abort and the mic responsive during slow read-only requests.
        # All state changes are still ordered as on the pipe.
        if kind == "request" and packet.get("path") in (
                "/api/voice", "/api/voice/start", "/api/connection/test"):
            return await self.respond(packet)
        async with self.ordered:
            if kind == "request":
                return await self.respond(packet)
            try:
                if kind == "op" and isinstance(data, dict):
                    await self.call.receive(data)
                elif kind == "pcm" and isinstance(data, str) and len(data) <= 21336:
                    await self.call.pcm(base64.b64decode(data, validate=True))
                else:
                    raise ValueError
            except Exception as exc:
                print("IPC event:", type(exc).__name__, file=sys.stderr)
                await self.call.send("error", detail="无法处理本地消息，请检查内容。")


async def run():
    # On Windows a blocking CRT read on redirected stdin can stall a native
    # library's first import. Import the optional DLLs before starting that read.
    # No model weights or audio devices are opened until the user enables mic.
    if server.asr.available():
        try:
            import numpy
            import sherpa_onnx
        except (ImportError, OSError):
            print("ASR libraries unavailable", file=sys.stderr)
    transport = httpx.ASGITransport(app=server.app, raise_app_exceptions=False)
    async with server.app.router.lifespan_context(server.app), httpx.AsyncClient(
        transport=transport, base_url="http://127.0.0.1", trust_env=False, follow_redirects=False,
        headers={"X-Amadeus": "1", "Content-Type": "application/json"},
    ) as client:
        engine = Engine(client)
        try:
            emit(type="ready")
            # Windows redirected stdin is a pipe, not an asyncio socket. One
            # outstanding read at a time leaves no waiting reader on shutdown.
            while line := await asyncio.to_thread(sys.stdin.buffer.readline):
                try:
                    packet = json.loads(line)
                except (ValueError, RecursionError):
                    print("Invalid IPC JSON", file=sys.stderr)
                    continue
                if not isinstance(packet, dict):
                    continue
                if packet.get("type") == "shutdown":
                    break
                if packet.get("type") == "reset":
                    await engine.close()
                    engine = Engine(client)
                    # Echo only a numeric handshake ID. Keep the original
                    # response for older clients that don't send one.
                    ident = packet.get("id")
                    emit(type="ready", **({"id": ident} if type(ident) is int else {}))
                else:
                    engine.schedule(packet)
        finally:
            await engine.close()


if __name__ == "__main__":
    asyncio.run(run())
