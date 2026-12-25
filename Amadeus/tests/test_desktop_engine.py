"""Black-box tests for the desktop pipe using a real isolated child process."""

import base64
import json
import os
from pathlib import Path
from queue import Queue
import subprocess
import sys
import tempfile
import threading
import unittest
import wave

from core import asr


ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "desktop" / "engine.py"
SAMPLE = asr.MODEL_DIR / "test_wavs" / "0.wav"

# Keep the real IPC, ASGI stack and task lifetimes. Substitute only the slow
# model calls. The binary response is an existing Mandarin test fixture.
STUBS = """
import asyncio, runpy, sys
from pathlib import Path
engine = Path(sys.argv[1])
sys.path.insert(0, str(engine.parents[1]))
import server

started = asyncio.Event()
cancelled = asyncio.Event()

async def speak(text, *args, **kwargs):
    if text == "wait":
        started.set()
        try:
            await asyncio.sleep(120)
        finally:
            cancelled.set()
    return (server.asr.MODEL_DIR / "test_wavs/0.wav").read_bytes()

@server.app.get("/api/probe")
async def probe(phase: str):
    await asyncio.wait_for((started if phase == "start" else cancelled).wait(), 4)
    return {"phase": phase}

async def delayed_reply(*args, **kwargs):
    try:
        yield {"zh": "稍等", "ja": "", "emotion": "neutral"}
        await asyncio.sleep(120)
    finally:
        Path("reply-closed").touch()

async def delayed_check(*args):
    started.set()
    try:
        await asyncio.sleep(2)
        return "stale result"
    finally:
        cancelled.set()

server.brain.configured = lambda: True
server.brain.check_connection = delayed_check
server.brain.reply = delayed_reply
server.voice.speak = speak
server.voice.stop = lambda: Path("lifespan-ended").touch()
runpy.run_path(str(engine), run_name="__main__")
"""


class DesktopEngineTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def start(self, stub=False):
        env = dict(os.environ, AMADEUS_DATA=str(self.home / "离线数据"),
                   AMADEUS_API_FILE=str(self.home / "local-api.json"),
                   AMADEUS_GSV_HOME=str(self.home / "no-tts"), AMADEUS_API_BASE="",
                   AMADEUS_MODEL="", AMADEUS_API_KEY="")
        cmd = [sys.executable, "-I", "-B", "-u", "-X", "utf8"]
        if stub:
            cmd.extend(["-c", STUBS])
        stderr = self.enterContext(tempfile.TemporaryFile())
        proc = subprocess.Popen([*cmd, str(ENGINE)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=stderr, cwd=self.home, env=env,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        lines = Queue()

        def read():
            for line in proc.stdout:
                lines.put(line)
            lines.put(None)

        reader = threading.Thread(target=read, daemon=True)
        reader.start()

        def close():
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=10)
            reader.join(timeout=5)
            proc.stdin.close()
            proc.stdout.close()

        self.addCleanup(close)
        self.proc, self.lines, self.stderr = proc, lines, stderr
        self.assertEqual(self.receive(), {"type": "ready"})

    def send(self, kind, **packet):
        line = json.dumps(dict(type=kind, **packet), ensure_ascii=False) + "\n"
        self.proc.stdin.write(line.encode("utf-8"))
        self.proc.stdin.flush()

    def receive(self):
        line = self.lines.get(timeout=20)
        if line is None:
            self.stderr.seek(0)
            self.fail(self.stderr.read().decode("utf-8", "replace"))
        return json.loads(line.decode("utf-8"))

    def event(self, kind):
        msg = self.receive()
        self.assertEqual(msg["type"], "event")
        self.assertEqual(msg["data"]["event"], kind, msg)
        return msg["data"]

    def response(self, ident, status=200):
        msg = self.receive()
        self.assertEqual(msg["type"], "response")
        self.assertEqual((msg["id"], msg["status"]), (ident, status), msg)
        if msg["binary"]:
            return base64.b64decode(msg["body"], validate=True)
        return json.loads(msg["body"])

    def stop(self, eof=False):
        if not eof:
            self.send("shutdown")
        self.proc.stdin.close()
        self.assertEqual(self.proc.wait(timeout=10), 0)
        self.assertIsNone(self.lines.get(timeout=5))

    def test_ordered_updates_recall_after_restart_and_utf8(self):
        self.start()
        self.send("request", id=1, method="GET", path="/api/state", body=None)
        self.assertFalse(self.response(1)["brain"]["configured"])
        self.send("request", id=2, path="/api/memories", method="POST",
                  body=json.dumps({"content": "我叫夜空", "importance": 5}, ensure_ascii=False))
        self.send("op", data={"op": "say", "text": "你记得我叫什么名字吗？"})
        self.send("request", id=3, method="GET", path="/api/history")
        self.assertEqual(self.response(2)["content"], "我叫夜空")
        accepted = self.event("accepted")
        self.assertIn("我叫夜空", accepted["recalled"])
        self.assertIsNone(self.event("done")["message"])
        self.assertEqual(self.response(3), [accepted["message"]])
        self.stop()
        self.start()
        self.send("request", id=4, method="GET", path="/api/memories?q=夜空")
        self.assertEqual(self.response(4)[0]["content"], "我叫夜空")
        self.stop(eof=True)

    def test_path_and_input_validation(self):
        self.start()
        for path in ("https://test.invalid/api/state", "//test.invalid/api/state",
                     "/web/index.html", "/api/../web/index.html", "/api/%2e%2e/web",
                     "/api/..\\web", "/api/state#fragment"):
            self.send("request", id=1, method="GET", path=path)
            self.response(1, 403)
        self.send("request", id=2, method="TRACE", path="/api/state")
        self.response(2, 405)
        self.send("request", id=3, method="POST", path="/api/memories", body={})
        self.response(3, 400)
        self.send("pcm", data="not_base64")
        self.event("error")
        self.send("request", id=4, method="GET", path="/api/health")
        self.assertEqual(self.response(4), {"app": "amadeus-local"})
        self.stop()

    def test_check_connection_can_be_cancelled_without_blocking_desktop(self):
        self.start(stub=True)
        self.send("request", id=1, path="/api/connection/test", method="POST",
                  body='{"base":"https://service.invalid","model":"draft"}')
        self.send("request", id=2, path="/api/probe?phase=start", method="GET")
        self.assertEqual(self.response(2)["phase"], "start")
        self.send("abort", id=1)
        self.send("request", id=3, path="/api/probe?phase=cancel", method="GET")
        self.assertEqual(self.response(3)["phase"], "cancel")
        self.stop()

    def test_abort_voice_does_not_block_commands_or_emit_late_response(self):
        self.start(stub=True)
        self.send("request", id=1, path="/api/voice", method="POST", body='{"text":"wait"}')
        self.send("request", id=2, path="/api/probe?phase=start", method="GET")
        self.assertEqual(self.response(2)["phase"], "start")
        self.send("abort", id=1)
        self.send("request", id=3, path="/api/probe?phase=cancel", method="GET")
        self.assertEqual(self.response(3)["phase"], "cancel")
        if SAMPLE.exists():
            self.send("request", id=4, path="/api/voice", method="POST", body='{"text":"fixture"}')
            self.assertEqual(self.response(4), SAMPLE.read_bytes())
        self.stop()
        self.assertTrue((self.home / "lifespan-ended").exists())

    def test_reset_and_eof_cancel_unfinished_stream(self):
        self.start(stub=True)
        closed = self.home / "reply-closed"
        for reset in (True, False):
            self.send("op", data={"op": "say", "text": "在吗？"})
            self.assertEqual(self.event("accepted")["turn"], 1)
            self.event("delta")
            if reset:
                self.send("reset")
                self.assertEqual(self.receive(), {"type": "ready"})
                self.assertTrue(closed.exists())
                closed.unlink()
                self.send("request", id=1, path="/api/history", method="GET")
                self.assertEqual([m["role"] for m in self.response(1)], ["user"])
            else:
                self.stop(eof=True)
                self.assertTrue(closed.exists())
                self.assertTrue((self.home / "lifespan-ended").exists())

    @unittest.skipUnless(asr.available() and SAMPLE.exists(), "run scripts/setup_asr.py first")
    def test_pcm_to_transcript_in_isolated_interpreter(self):
        self.start()
        self.send("op", data={"op": "mic", "on": True})
        self.assertTrue(self.event("mic")["on"])
        with wave.open(str(SAMPLE), "rb") as wavefile:
            pcm = wavefile.readframes(wavefile.getnframes()) + bytes(32000)
        for i in range(0, len(pcm), 1280):
            self.send("pcm", data=base64.b64encode(pcm[i:i + 1280]).decode("ascii"))
        self.send("op", data={"op": "mic", "on": False})
        events = []
        while True:
            event = self.receive()["data"]
            if event["event"] == "mic":
                self.assertFalse(event["on"])
                break
            events.append(event)
        self.assertTrue(any(e.get("partial") for e in events))
        final = [e["final"] for e in events if e.get("final")]
        self.assertEqual(len(final), 1)
        self.assertIn("研究感兴趣", final[0])
        self.send("request", id=1, path="/api/history", method="GET")
        self.assertEqual([(m["origin"], m["zh"]) for m in self.response(1)], [("mic", final[0])])
        self.stop()
