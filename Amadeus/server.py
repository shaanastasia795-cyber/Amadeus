"""Amadeus local application. Start with run.py."""
import asyncio
import contextlib
import json
import logging
import os
import re
import time
from contextlib import asynccontextmanager
from itertools import permutations
from pathlib import Path
from typing import Literal
from uuid import uuid4
from weakref import WeakSet

from fastapi import FastAPI, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator

from core import asr, brain, consolidation, learning, performance, topics
from core.memory_worker import MemoryWorker, provider
from core.studio import Studio, quiet
from core.voice import Voice, VoiceError
from core.voice_profiles import SAMPLE
from core.voice_style import STYLES

ROOT = Path(__file__).resolve().parent
PROJECT = ROOT.parent
DATA = Path(os.environ.get("AMADEUS_DATA") or ROOT / "data")
studio = Studio(DATA / "amadeus.sqlite3")
voice = Voice(DATA)
topic_lock = asyncio.Lock()
calls = WeakSet()
log = logging.getLogger("amadeus")
CAMERA_CHANGED = "会话或对话接口已变更，本轮未发送。请核对设置后重新开启摄像头。"
api_file = Path(os.environ.get("AMADEUS_API_FILE") or ROOT / "api.json")
keys = ("AMADEUS_API_BASE", "AMADEUS_MODEL", "AMADEUS_API_KEY")
external_config = any(os.getenv(k, "").strip() for k in keys)
config_error = False
if not external_config and api_file.exists():
    try:
        config = json.loads(api_file.read_text(encoding="utf-8-sig"))
        if not isinstance(config, dict) or any(not isinstance(config.get(k, ""), str) for k in keys):
            raise ValueError
        os.environ.update({k: config.get(k, "").strip() for k in keys})
    except (ValueError, OSError, RecursionError):
        config_error = True
        log.warning("Unable to read model configuration, starting offline")


def contact_provider(prefs):
    # The old permission covered at most one memory and no chat excerpts.
    return ("context-v1:" if prefs["topic_mode"] == "mixed" else "") + provider()


def save_preferences(prefs):
    # The opt-in belongs to this model and endpoint, including across restarts.
    with studio.db() as db:
        studio.put("prefs", prefs, db)
        studio.put("prefs_version", uuid4().hex, db)
        studio.put("contact_provider", contact_provider(prefs) if prefs["proactive"] and brain.configured() else None, db)
        studio.put("context_provider", provider(), db)


def restore_permissions():
    # A change via api.json or the environment bypasses PUT /connection.
    prefs = studio.prefs()
    previous = studio.get("context_provider")
    changed = previous != provider()
    if changed:
        if previous is not None:
            studio.barrier()
        prefs.update(reflect=False, continuity=False)
    if (prefs["proactive"] and brain.configured()
            and studio.get("contact_provider") != contact_provider(prefs)):
        prefs.update(proactive=False, background=False)
    if changed or prefs != studio.prefs():
        save_preferences(prefs)


restore_permissions()


async def cleanup():
    while True:
        await asyncio.sleep(60)
        voice.expire()


worker = MemoryWorker(studio)


@asynccontextmanager
async def lifespan(_):
    timer = asyncio.create_task(cleanup())
    maintenance = asyncio.create_task(worker.run())
    try:
        yield
    finally:
        timer.cancel()
        maintenance.cancel()
        await asyncio.gather(timer, maintenance, return_exceptions=True)
        voice.stop()


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.mount("/web", StaticFiles(directory=ROOT / "web"), name="web")
app.mount("/assets/standing", StaticFiles(directory=PROJECT / "Kurisu_R16_1/Model/Standing", check_dir=False))

# Keep the QA renders, archives and other experiments outside the web root.
TRANSITIONS = PROJECT / "Kurisu_R17_Kling/Transitions"
TRANSITION_FILES = {
    "manifest.json": TRANSITIONS / "Fast144/manifest.json",
    "rig.json": TRANSITIONS / "poses/rig.json",
    "hair.jpg": TRANSITIONS.parent / "Flow_4K/Flow_披发补画.jpg",
    **{f"clips/{a}{b}.mp4": TRANSITIONS / f"Fast144/clips/{a}{b}.mp4"
       for a, b in permutations("ABCDE", 2)},
}


def local(headers):
    host = headers.get("host", "")
    return (re.fullmatch(r"(?:127\.0\.0\.1|localhost|testserver)(?::\d{1,5})?", host)
            and headers.get("origin", "http://" + host) == "http://" + host
            and headers.get("sec-fetch-site", "none") in {"same-origin", "none"})


@app.middleware("http")
async def protect(request: Request, call_next):
    h = request.headers
    if not local(h) or (request.method not in ("GET", "HEAD") and h.get("x-amadeus") != "1"):
        return Response(status_code=403)
    r = await call_next(request)
    r.headers["Cache-Control"] = "no-store" if not request.url.path.startswith("/assets/") else "private, max-age=3600"
    r.headers["Content-Security-Policy"] = ("default-src 'self'; connect-src 'self' blob: ws://127.0.0.1:* ws://localhost:*; "
                                            "script-src 'self' 'wasm-unsafe-eval'; img-src 'self' data: blob:; media-src 'self' blob:; "
                                            "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'")
    r.headers["X-Content-Type-Options"] = "nosniff"
    return r


@app.exception_handler(VoiceError)
@app.exception_handler(ValueError)
async def invalid(_, exc):
    return JSONResponse({"detail": str(exc)}, status_code=400)


@app.exception_handler(KeyError)
async def missing(_, exc):
    return JSONResponse({"detail": "该条记录已不存在，请刷新后重试。"}, status_code=404)


@app.get("/")
async def index():
    return FileResponse(ROOT / "web/index.html")


@app.get("/api/expression-preview")
def expression_preview():
    """Local sample, parsed and staged exactly like a finished model reply."""
    sample = """EMOTION: curious | doubt
ZH: 两组读数一样？
JA: 両方とも同じ値？
EMOTION: surprised | startle
ZH: 等等，误差是零？
JA: 待って、誤差がゼロ？
EMOTION: curious | stars
ZH: 这就有意思了。
JA: それは面白いわね。
EMOTION: annoyed | sweat
ZH: ……你把同一份表发了两遍。
JA: ……同じ表を二回送ったのね。
EMOTION: shy | blush
ZH: 我还真期待了一下。
JA: ちょっと期待しちゃった。
EMOTION: happy | wink
ZH: 这次就替你保密吧。
JA: 今回は内緒にしておくね。"""
    return performance.plan(brain._snapshot(sample, final=True, with_pairs=True)["pairs"])


@app.get("/api/health")
async def health():
    return {"app": "amadeus-local"}


@app.get("/assets/preview/live2dcubismcore.min.js")
async def sdk():
    return FileResponse(PROJECT / "交付/preview/live2dcubismcore.min.js", media_type="application/javascript")


@app.api_route("/assets/transitions/{name:path}", methods=["GET", "HEAD"])
async def transition_asset(name: str):
    file = TRANSITION_FILES.get(name)
    if file is None or not file.is_file():
        return Response(status_code=404)
    types = {".mp4": "video/mp4", ".json": "application/json", ".jpg": "image/jpeg"}
    return FileResponse(file, media_type=types[file.suffix])


@app.get("/assets/lab.png")
async def lab():
    return FileResponse(ROOT / "web/lab/assets/poster.png")


@app.get("/assets/sample.wav")
async def sample():
    return FileResponse(SAMPLE, media_type="audio/wav")


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class MemoryEdit(Payload):
    content: str = Field(min_length=1, max_length=500)
    importance: int = Field(ge=1, le=5)


class MemoryNew(MemoryEdit):
    kind: str = "fact"


class Reminder(Payload):
    title: str = Field(min_length=1, max_length=160)
    due: float = Field(allow_inf_nan=False)


class Preferences(Payload):
    expected_version: str | None = None
    auto_memory: bool
    reflect: bool = False
    use_memory: bool
    proactive: bool
    quiet_from: int = Field(ge=0, le=23)
    quiet_to: int = Field(ge=0, le=23)
    cooldown: int = Field(ge=1, le=1440)
    idle: int = Field(ge=10, le=7200)
    topic_mode: Literal["mixed", "memory", "fresh"] = "mixed"
    daily_limit: int = Field(default=3, ge=1, le=10)
    background: bool = False
    reply_length: Literal["auto", "short", "detailed"] = "auto"
    banter: Literal["auto", "less", "more"] = "auto"
    questions: Literal["auto", "less"] = "auto"
    continuity: bool = False


class Resume(Payload):
    session: str = Field(min_length=1, max_length=128)
    expected_session: str = Field(min_length=1, max_length=128)


class Snooze(Payload):
    paused: bool


class Speech(Payload):
    text: str = Field(min_length=1, max_length=360)
    emotion: str = "neutral"
    style: str | None = None

    @field_validator("style")
    @classmethod
    def known_style(cls, value):
        if value is not None and value not in STYLES:
            raise ValueError("未知语气")
        return value


class Connection(Payload):
    base: str = Field(max_length=500)
    model: str = Field(max_length=200)
    key: str = Field(default="", max_length=3000)
    keep_key: bool = False


def camera_target():
    # A browser tab can outlive a change of model or a new conversation in
    # another tab. Never deliver its picture into that different context.
    return provider() + ":" + studio.get("session")


def status():
    now = time.time()
    prefs = studio.prefs()
    return dict(brain=brain.status() | dict(base=os.getenv(keys[0], ""), provider=camera_target(), locked=external_config,
                                           has_key=bool(os.getenv(keys[2])), config_error=config_error),
                prefs=prefs, prefs_version=studio.get("prefs_version", ""), affect=studio.affect(),
                voice=voice.state(), initiative=studio.initiative(now),
                session=studio.get("session"), asr=asr.available(), reminders=studio.reminders(),
                memories=studio.memory.count(), quiet=quiet(prefs, now))


@app.get("/api/state")
async def state():
    return status()


def connection_values(data: Connection, previous):
    if data.keep_key and data.base != previous[0] and previous[2]:
        raise ValueError("变更服务地址时请重新填写密钥，或取消保留原密钥。")
    return data.base, data.model, previous[2] if data.keep_key else data.key


@app.post("/api/connection/test")
async def test_connection(data: Connection):
    current = [os.getenv(k, "") for k in keys]
    values = current if external_config else connection_values(data, current)
    try:
        return {"message": await brain.check_connection(*values)}
    except brain.BrainError as exc:
        raise ValueError(str(exc)) from None


@app.put("/api/connection")
async def connection(data: Connection):
    global config_error
    if external_config:
        raise ValueError("启动环境已指定配置，请修改环境变量后重启。")
    previous = [os.getenv(k, "") for k in keys]
    vals = dict(zip(keys, connection_values(data, previous)))
    os.environ.update(vals)
    try:
        if any(vals.values()) and not brain.configured():
            raise ValueError("请核对模型名、API 地址和密钥。远端服务必须使用 HTTPS。")
        tmp = api_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(vals, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(api_file)
    except BaseException:
        os.environ.update(dict(zip(keys, previous)))
        raise
    config_error = False
    studio.barrier()
    worker.reset()
    if previous[:2] != [data.base, data.model] or not brain.configured():
        prefs = studio.prefs() | {"reflect": False, "continuity": False}
        if brain.configured():
            prefs.update(proactive=False, background=False)
        save_preferences(prefs)
    return status()


@app.get("/api/history")
async def history(session: str | None = None, before: int | None = None):
    return studio.history(session=session, before=before)


@app.get("/api/playback/{message_id}")
async def playback(message_id: int):
    return studio.playback(message_id)


@app.get("/api/sessions")
async def sessions(limit: int | None = Query(None, ge=1, le=101),
                   before: int | None = Query(None, ge=1, le=2**63-1)):
    return studio.sessions(limit=limit, before=before)


@app.post("/api/session")
async def session():
    studio.new_session()
    worker.changed(True)
    return status()


@app.post("/api/session/resume")
async def resume(data: Resume):
    studio.new_session(resume=data.session, expected=data.expected_session)
    worker.changed(True)
    return status()


@app.put("/api/preferences")
async def preferences(data: Preferences):
    if data.expected_version is not None and data.expected_version != studio.get("prefs_version", ""):
        raise ValueError("另一个窗口已更新配置。请重新打开此页核对后再保存。")
    before = studio.prefs()
    if data.use_memory != before["use_memory"]:
        studio.barrier()
    prefs = data.model_dump(exclude={"expected_version"})
    prefs["background"] = data.background and data.proactive
    if prefs != before:
        studio.contact_revision += 1
    if not data.proactive:
        studio.snooze(False, time.time())
    prefs["reflect"] = data.reflect and data.auto_memory and data.use_memory and brain.configured()
    prefs["continuity"] = data.continuity and data.use_memory and brain.configured()
    if before["continuity"] and not prefs["continuity"]:
        studio.generation += 1
    if any(prefs[k] != before[k] for k in ("use_memory", "auto_memory", "reflect")):
        worker.reset()
        worker.changed(True)
    save_preferences(prefs)
    return status()


@app.post("/api/proactive/snooze")
async def snooze(data: Snooze):
    studio.snooze(data.paused, time.time())
    return status()


@app.get("/api/memories")
async def memories(q: str = "", archived: bool = False, archived_only: bool = False,
                   limit: int | None = Query(None, ge=1, le=101),
                   offset: int = Query(0, ge=0, le=2**31-1)):
    return studio.memory.list(q, archived=archived, archived_only=archived_only, limit=limit, offset=offset)


@app.get("/api/memory/status")
async def memory_status():
    return worker.status()


@app.post("/api/memory/consolidate")
async def consolidate():
    worker.changed(True)
    return worker.status()


@app.get("/api/recall")
async def recall(q: str):
    version = studio.generation
    rows = await asyncio.to_thread(studio.memory.recall, q, profile=False)
    return rows if version == studio.generation else []


@app.post("/api/memories")
async def add(data: MemoryNew):
    item = studio.memory.add(**data.model_dump())
    worker.changed(True)
    return item


@app.put("/api/memories/{id}")
async def update(id: int, data: MemoryEdit):
    row = studio.memory.update(id, data.content, data.importance)
    studio.barrier()
    worker.reset()
    worker.changed(True)
    return row


@app.delete("/api/memories/{id}")
async def delete(id: int):
    studio.memory.delete(id)
    studio.barrier()
    worker.reset()
    worker.changed(True)
    return status()


@app.delete("/api/memories")
async def clear():
    studio.memory.clear()
    studio.barrier()
    worker.reset()
    worker.changed(True)
    return status()


@app.delete("/api/data")
async def erase():
    studio.erase()
    worker.reset()
    worker.changed(True)
    return status()


@app.post("/api/reminders")
async def remind(data: Reminder):
    studio.add_reminder(data.title, data.due)
    return status()


@app.delete("/api/reminders/{id}")
async def cancel(id: int):
    studio.cancel(id)
    return status()


@app.post("/api/voice/start")
async def start_voice():
    await voice.start()
    return dict(voice=voice.state())


@app.post("/api/voice")
async def speech(data: Speech, request: Request):
    wav = await voice.speak(data.text, data.emotion, request.is_disconnected, style=data.style)
    return Response(wav, media_type="audio/wav")


class Call:
    def __init__(self, ws):
        self.ws = ws
        self.task = None
        self.rec = None
        self.rec_generation = None
        self.mic_views = False
        self.waiting_view = None
        self.last_asr = None
        self.interrupted_by_speech = False
        self.last_active = time.monotonic()
        self.request_id = 0
        self.automatic = False
        self.foreground_until = 0
        calls.add(self)

    def other_active(self, background):
        # A background tab must not interrupt a focused tab or a pending reply.
        now = time.monotonic()
        return any(c is not self and ((c.task and not c.task.done() and not c.automatic)
                   or (background and c.foreground_until > now)) for c in calls)

    async def send(self, event, **payload):
        await self.ws.send_json(dict(event=event, turn=self.request_id, **payload))

    async def cancel(self):
        self.waiting_view = None
        if self.task and not self.task.done():
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.task
        self.task = None
        self.automatic = False
        self.request_id += 1

    async def ask(self, text, origin, *, captured=None, view=None):
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 4000:
            return await self.send("error", detail="请输入 1 至 4000 字。")
        text = text.strip()
        await self.cancel()
        if view and "target" in view and view["target"] != camera_target():
            return await self.send("error", detail="会话或接口已切换，本轮未发送。请核对后重试。",
                                   stale=True, stop_camera=True, unsent=text)
        if view and view.get("camera") is not None and view.get("provider") != camera_target():
            return await self.send("error", detail=CAMERA_CHANGED, stop_camera=True)
        if captured is not None and captured != studio.generation:
            return await self.reset_capture()
        self.last_active = time.monotonic()
        data = studio.accept(text, origin, defer_recall=True)
        rev = studio.generation
        if data["changes"]["removed"]:
            worker.reset()
        review = None
        if not data["notice"]:
            review = worker.enqueue(data["message"])
            if studio.prefs()["use_memory"]:
                hits = await asyncio.to_thread(studio.memory.recall, text)
                if rev != studio.generation:
                    return await self.send("interrupted")
                data["recalled"] = studio.combine(data["changes"], hits)
        if origin == "mic":
            self.rec_generation = rev
            if self.mic_views and not data["notice"] and brain.configured():
                # Only a completed, non-local utterance needs a view. Wait in
                # generate(), leaving receive() free for the response or a stop.
                self.waiting_view = asyncio.get_running_loop().create_future()
        await self.send("accepted", message=data["message"], affect=data["affect"],
                        local=bool(data["notice"]),
                        want_view=self.waiting_view is not None,
                        saved=[m["content"] for m in data["changes"]["saved"]],
                        removed=len(data["changes"]["removed"]),
                        recalled=[m["content"] for m in data["recalled"]])
        if rev != studio.generation:
            return await self.send("interrupted")
        if data["notice"]:
            msg = studio.log("system", data["notice"], origin="local")
            return await self.send("done", message=msg)
        if not brain.configured():
            return await self.send("done", message=None)
        recent = studio.history(prompt=True, before=data["message"]["id"])
        past = [] if recent else studio.previous_exchange(data["message"]["id"], time.time())
        notes = data["recalled"] + past + consolidation.context(studio, data["recalled"], recent)
        self.task = asyncio.create_task(self.generate(text, recent, notes, rev, review=review, view=view))

    async def generate(self, text, history, memories, rev, review=None, view=None):
        def stale():
            return rev != studio.generation

        last = None
        sent, sequence = 0, []
        affect = studio.dialogue_state()
        try:
            if self.waiting_view is not None:
                try:
                    view = await asyncio.wait_for(self.waiting_view, timeout=2)
                except TimeoutError:
                    # A suspended client must not stall ASR or reuse an older picture.
                    view = None
                finally:
                    self.waiting_view = None
            if stale():
                return await self.send("interrupted")
            view = view or {}
            camera = view.get("camera")
            if camera is not None and view.get("provider") != camera_target():
                raise brain.VisionError(CAMERA_CHANGED)
            async for part in brain.reply(text, history, memories, affect, with_pairs=True,
                                          lab=view.get("lab"), camera=camera):
                if stale():
                    return await self.send("interrupted")
                pairs, complete = part.get("pairs", ()), part.get("complete", 0)
                cues = performance.plan(pairs[sent:complete], affect)
                sent = max(sent, complete)
                sequence.extend(cues)
                attached = last is None and camera is not None
                last = {key: part[key] for key in ("zh", "ja", "emotion")}
                await self.send("delta", **last, cues=cues, attached=attached)
            if stale() or last is None:
                return await self.send("interrupted")
            # No trailing newline is required. A late EMOTION label must not
            # retag speech which has already been queued.
            tail = performance.plan(pairs[sent:], affect)
            sequence.extend(tail)
            if sequence:
                last["emotion"] = sequence[-1]["emotion"]
            message = studio.finish(**last, cues=sequence)
            if review == worker.revision:
                worker.enqueue(message)
            if memories and studio.prefs()["use_memory"]:
                learning.reinforce(studio.memory, memories)
            await self.send("done", message=message, cues=tail)
        except brain.BrainError as exc:
            await self.send("error", detail=str(exc), stop_camera=isinstance(exc, brain.VisionError))
        except (WebSocketDisconnect, OSError):
            return
        except Exception:
            log.exception("Chat stream interrupted")
            await self.send("error", detail="回复中断，请检查服务状态后重试。")
        finally:
            self.last_active = time.monotonic()

    async def reset_capture(self):
        self.rec = self.last_asr = None
        await self.send("mic", on=False, detail="会话或记忆已变更，旧录音已丢弃。请重新开启麦克风。")

    async def pcm(self, buf):
        if not self.rec or len(buf) > 16000 or len(buf) % 2:
            return
        captured = self.rec_generation
        if captured != studio.generation:
            return await self.reset_capture()
        out = await asyncio.to_thread(self.rec.feed, buf)
        if captured != studio.generation:
            return await self.reset_capture()
        if out == self.last_asr:
            return
        if out["speech"]:
            self.last_active = time.monotonic()
            # VAD alone can fire on a cough or speaker echo. Wait for a lexical
            # partial before interrupting playback, and interrupt only once per turn.
            if out["partial"] and not self.interrupted_by_speech:
                self.interrupted_by_speech = True
                await self.cancel()
                await self.send("interrupted")
        else:
            self.interrupted_by_speech = False
        self.last_asr = out
        await self.send("asr", **out)
        if out["final"]:
            await self.ask(out["final"], "mic", captured=captured)

    async def open_topic(self, topic, *, invited=False, background=False, lab=None):
        """The scheduler never passes an invented utterance through accept()."""
        await self.cancel()
        if not topic:
            note = ("当前没有合适的记忆可以跟进。可在「提醒」切换到自主选题。" if brain.configured()
                    else "请先连接对话 API，让红莉栖自主选题。离线时只能跟进已有记忆。")
            return await self.send("interrupted", detail=note)
        self.automatic = not invited
        self.last_active = time.monotonic()
        opening = self.deliver_topic(topic, invited, background, studio.generation, studio.contact_revision, lab)
        if brain.configured():
            self.task = asyncio.create_task(opening)
        else:
            await opening

    async def deliver_topic(self, topic, invited, background, rev, contact_rev, lab=None):
        origin = "invited" if invited else "proactive"
        online = brain.configured()

        def stale():
            if rev != studio.generation or contact_rev != studio.contact_revision:
                return True
            # Recheck opt-out, quiet hours, another tab and background memory edits.
            if invited:
                return studio.invited_topic(time.time(), online=online) != topic
            selected = studio.next_topic(time.time(), float("inf"), background=background, online=online)
            return selected != topic or self.other_active(background)

        async def skip(detail):
            if not invited:
                # Never turn a provider failure or a repeated line into a paid retry loop.
                studio.put("contact_retry", time.time() + max(900, studio.prefs()["cooldown"] * 60))
            await self.send("interrupted", detail=detail if invited else "")

        try:
            if topic_lock.locked() or stale():
                if invited:
                    await self.send("interrupted")
                return
            async with topic_lock:
                line = None
                affect = studio.dialogue_state()
                if online:
                    await self.send("thinking", origin=origin, background=background)
                    if stale():
                        return await self.send("interrupted")
                    history, notes = studio.opening_context(topic, time.time())
                    mode = ("跟进这件事" if "id" in topic else "自主选题")
                    if invited:
                        mode = "应邀开场，" + mode
                    try:
                        async for part in brain.reply(mode, history, notes, affect,
                                                      proactive=True, with_pairs=True, lab=lab):
                            if rev != studio.generation or contact_rev != studio.contact_revision:
                                return await self.send("interrupted")
                            pairs = part.get("pairs")
                            line = pairs[0] if pairs else (part["emotion"], part["zh"], part["ja"])
                    except brain.BrainError as exc:
                        if stale():
                            return await self.send("interrupted")
                        return await skip(str(exc))
                    if stale() or studio.opening_context(topic, time.time()) != (history, notes):
                        return await self.send("interrupted")
                    if not line or not line[1] or not line[2]:
                        return await skip("没有收到完整的双语开场，请稍后再试。")
                    if topics.repeated(line[1], studio.previous_openings()):
                        return await skip("这次和之前的开场太相似，已跳过。")
                else:
                    line = ("curious", topics.memory_opening(topic), "")
                emotion, zh, ja = line[:3]
                cues = performance.plan([line], affect)
                if cues:
                    emotion = cues[-1]["emotion"]
                msg = studio.finish(zh, ja, emotion, origin=origin, cues=cues, topic=topic, now=time.time())
                await self.send("done", message=msg, cues=cues, background=background)
        except (WebSocketDisconnect, OSError):
            return
        except Exception:
            log.exception("Conversation starter interrupted")
            await self.send("error", detail="这次没能发起话题，请稍后再试。")
        finally:
            self.automatic = False
            self.last_active = time.monotonic()

    async def defer(self):
        if self.automatic:
            await self.cancel()
            await self.send("interrupted")
        self.last_active = time.monotonic()

    async def tick(self, data):
        now = time.time()
        background = bool(data.get("background"))
        self.foreground_until = 0 if background else time.monotonic() + 8
        if "session" in data and data["session"] != studio.get("session"):
            return await self.defer()
        if reminder := studio.due(now):
            await self.defer()
            await self.send("reminder", message=reminder)
            return
        if data.get("busy", True) or (self.last_asr and self.last_asr["speech"]):
            return await self.defer()
        if (self.task and not self.task.done()) or topic_lock.locked() or self.other_active(background):
            self.last_active = time.monotonic()
            return
        idle = min(time.monotonic() - self.last_active, float(data.get("idle", 0)))
        if topic := studio.next_topic(now, idle, background=background, online=brain.configured()):
            await self.open_topic(topic, background=background, lab=data.get("lab"))

    async def receive(self, data):
        op = data.get("op")
        if (op == "invite" or (op == "mic" and data.get("on"))) and (
                "target" in data and data["target"] != camera_target()):
            if op == "mic":
                await self.reset_capture()
            return await self.send("error", detail="会话或接口已切换，请核对后重试。",
                                   stale=True, stop_camera=True)
        if op == "say":
            await self.ask(data.get("text"), "keyboard", view=data)
        elif op == "view":
            if (data.get("turn") == self.request_id and self.waiting_view is not None
                    and not self.waiting_view.done()):
                self.waiting_view.set_result(data)
        elif op == "invite":
            if (self.task and not self.task.done()) or topic_lock.locked():
                return await self.send("error", detail="请等当前对话结束后再发起话题。")
            await self.open_topic(studio.invited_topic(time.time(), online=brain.configured()),
                                  invited=True, lab=data.get("lab"))
        elif op == "defer":
            await self.defer()
        elif op == "stop":
            await self.cancel()
            self.last_active = time.monotonic()
            await self.send("interrupted")
        elif op == "mic":
            if data.get("on"):
                try:
                    self.mic_views = data.get("with_view") is True
                    self.rec_generation = studio.generation
                    self.rec = await asyncio.to_thread(asr.Recognizer)
                    if self.rec_generation != studio.generation:
                        return await self.reset_capture()
                    self.last_asr = None
                    self.interrupted_by_speech = False
                    await self.send("mic", on=True)
                except Exception:
                    await self.send("mic", on=False, detail="识别模型未就绪，请运行 scripts/setup_asr.py。")
            else:
                captured = self.rec_generation
                submit = self.rec and captured == studio.generation and not data.get("discard")
                final = await asyncio.to_thread(self.rec.finish) if submit else ""
                if submit and captured != studio.generation:
                    return await self.reset_capture()
                self.rec = None
                self.last_asr = None
                await self.send("mic", on=False)
                if final:
                    await self.ask(final, "mic", captured=captured)
        elif op == "tick":
            await self.tick(data)


@app.websocket("/ws")
async def socket(ws: WebSocket):
    if not local(ws.headers):
        return await ws.close(code=1008)
    await ws.accept()
    call = Call(ws)
    try:
        while True:
            event = await ws.receive()
            if event["type"] == "websocket.disconnect":
                break
            try:
                if event.get("bytes") is not None:
                    await call.pcm(event["bytes"])
                else:
                    data = json.loads(event["text"])
                    if isinstance(data, dict):
                        await call.receive(data)
            except (ValueError, TypeError):
                await call.send("error", detail="无法处理这条消息，请检查内容。")
    except (WebSocketDisconnect, OSError):
        pass
    finally:
        calls.discard(call)
        await call.cancel()
