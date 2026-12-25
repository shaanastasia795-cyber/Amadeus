"""Exercise the local app, including HTTP and WebSocket traffic, in a fresh sandbox.

The only audio fixture is the Mandarin recognition model's own test utterance.
No service credentials, model API, microphone or speech synthesizer are used.
"""

import asyncio
from contextlib import ExitStack
from datetime import datetime, timedelta
from importlib.util import module_from_spec, spec_from_file_location
import os
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import wave

import httpx
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from core import asr, brain


ROOT = Path(__file__).resolve().parents[1]
SAMPLE = asr.MODEL_DIR / "test_wavs" / "0.wav"


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {
            "AMADEUS_DATA": str(self.home / "测试数据"),
            "AMADEUS_API_FILE": str(self.home / "isolated.json"),
            "AMADEUS_GSV_HOME": str(self.home / "no-tts"),
            "AMADEUS_API_BASE": "", "AMADEUS_API_KEY": "", "AMADEUS_MODEL": "",
        }))
        self.enterContext(patch.object(httpx.AsyncHTTPTransport, "handle_async_request",
                                       side_effect=AssertionError("unexpected outgoing request")))
        self.lifetime = self.enterContext(ExitStack())
        self.boot()

    def boot(self):
        # server.py opens its database during module initialization. Only import
        # it after setting the isolated environment, even for a simulated restart.
        self.lifetime.close()
        spec = spec_from_file_location("isolated_amadeus", ROOT / "server.py")
        self.app = module_from_spec(spec)
        spec.loader.exec_module(self.app)
        self.assertTrue(self.app.studio.path.is_relative_to(self.home))
        self.assertTrue(self.app.api_file.is_relative_to(self.home))

        # WS receive_json() has no built-in deadline. Fail a stalled regression
        # instead of blocking the whole test suite on an expected event.
        async def bounded(scope, receive, send):
            async with asyncio.timeout(30 if scope["type"] == "websocket" else None):
                await self.app.app(scope, receive, send)

        self.client = self.lifetime.enter_context(TestClient(bounded, headers={"X-Amadeus": "1"}))

    def api(self, path="state", method="GET", **body):
        response = self.client.request(method, "/api/" + path, json=body or None)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def event(self, ws, kind):
        message = ws.receive_json()
        self.assertEqual(message["event"], kind, message)
        return message

    def say(self, ws, text):
        ws.send_json({"op": "say", "text": text})
        return self.event(ws, "accepted")

    def test_offline_recall_correction_restart_and_erase(self):
        initial = self.api()
        self.assertFalse(initial["brain"]["configured"])
        with self.client.websocket_connect("/ws") as ws:
            first = self.say(ws, "我叫晓曦，我住在苏州。")
            self.assertIsNone(self.event(ws, "done")["message"])
            self.assertEqual(self.api("memories?q=苏州")[0]["source_id"], first["message"]["id"])
            second = self.say(ws, "以后就叫我暮色吧。")
            self.assertEqual(second["removed"], 1)
            self.assertEqual(second["saved"], ["我叫暮色"])
            self.event(ws, "done")
        self.boot()
        self.assertEqual(self.api()["session"], initial["session"])
        self.assertEqual(len(self.api("history")), 2)
        self.assertGreater(self.api()["affect"]["familiarity"], 0)
        self.assertNotEqual(self.api("session", "POST")["session"], initial["session"])
        self.assertEqual(self.api("history"), [])
        with self.client.websocket_connect("/ws") as ws:
            recalled = self.say(ws, "你记得我叫什么名字吗？")["recalled"]
            self.assertIn("我叫暮色", recalled)
            self.assertNotIn("我叫晓曦", recalled)
            self.event(ws, "done")
            self.assertEqual(self.say(ws, "请忘掉我的名字。")["removed"], 1)
            self.assertEqual(self.event(ws, "done")["message"]["role"], "system")
        self.assertEqual(len(self.api("sessions")), 2)
        self.assertEqual([m["content"] for m in self.api("memories")], ["我住在苏州"])
        self.api("data", "DELETE")
        self.boot()
        for path in ("sessions", "history", "memories"):
            self.assertEqual(self.api(path), [])
        self.assertEqual(self.api()["affect"]["familiarity"], 0)

    def test_persistent_config_and_origin_checks(self):
        key = "only-a-fixture"
        status = self.api("connection", "PUT", base="https://test.invalid/v1", model="mock", key=key)
        self.assertTrue(status["brain"]["configured"])
        self.assertNotIn(key, str(status))
        # Emulate a fresh process with the same settings file.
        with patch.dict(os.environ, AMADEUS_API_BASE="", AMADEUS_API_KEY="", AMADEUS_MODEL=""):
            self.boot()
            self.assertTrue(self.api()["brain"]["has_key"])
            self.assertNotIn(key, str(self.api()))
            changed = self.client.put("/api/connection", json={
                "base": "https://another.invalid/v1", "model": "mock", "keep_key": True,
            })
            self.assertEqual(changed.status_code, 400)
            self.assertEqual(self.api()["brain"]["base"], "https://test.invalid/v1")
        for headers in ({"Origin": "https://other.invalid"}, {"Host": "other.invalid"},
                        {"Sec-Fetch-Site": "cross-site"}):
            with self.subTest(headers=headers):
                self.assertEqual(self.client.get("/api/state", headers=headers).status_code, 403)
                with self.assertRaises(WebSocketDisconnect) as ctx:
                    with self.client.websocket_connect("/ws", headers=headers):
                        self.fail("untrusted websocket established")
                self.assertEqual(ctx.exception.code, 1008)
        self.client.headers.pop("X-Amadeus")
        self.assertEqual(self.client.post("/api/session").status_code, 403)
        self.assertEqual(self.client.get("/api/state").headers["cache-control"], "no-store")

    def test_check_connection_uses_draft_without_saving_or_forwarding_a_key_to_another_host(self):
        self.api("connection", "PUT", base="https://first.invalid/v1", model="old", key="saved-fixture")
        before = self.app.api_file.read_bytes()
        draft = dict(base="https://first.invalid/v1", model="new", keep_key=True)
        with patch.object(brain, "check_connection", return_value="已找到") as check:
            result = self.api("connection/test", "POST", **draft)
            check.assert_awaited_once_with(draft["base"], "new", "saved-fixture")
            self.assertEqual(result, {"message": "已找到"})
            other = draft | {"base": "https://other.invalid/v1"}
            self.assertEqual(self.client.post("/api/connection/test", json=other).status_code, 400)
            check.assert_awaited_once()
            self.api("connection/test", "POST", **(other | {"keep_key": False, "key": "new-fixture"}))
            check.assert_awaited_with(other["base"], "new", "new-fixture")
            check.side_effect = brain.BrainError("认证失败（HTTP 401）")
            error = self.client.post("/api/connection/test", json=draft)
            self.assertEqual(error.status_code, 400)
            self.assertEqual(error.json(), {"detail": "认证失败（HTTP 401）"})
        self.assertEqual(self.app.api_file.read_bytes(), before)
        self.assertEqual(brain._config()[1:], ("old", "saved-fixture"))
        self.assertEqual(self.api("history"), [])

    def test_streaming_interrupt_and_forgetting_barrier(self):
        # Replace only the provider I/O. Actual prompt assembly, stream parsing,
        # cancellation, persistence and WS framing remain under test.
        calls = []
        release = threading.Event()
        closed = threading.Event()

        async def tokens(_, endpoint, payload):
            calls.append(payload["messages"])
            try:
                yield "EMOTION: curious\nZH: 我想"
                async with asyncio.timeout(5):
                    while not release.is_set():
                        await asyncio.sleep(.01)
                yield "到了。\nJA: 分かった。"
            finally:
                closed.set()

        self.enterContext(patch.object(brain, "_tokens", tokens))
        self.api("connection", "PUT", base="https://test.invalid/v1", model="mock")
        with self.client.websocket_connect("/ws") as ws:
            first = self.say(ws, "我叫晓曦。")
            self.assertEqual(self.event(ws, "delta")["turn"], first["turn"])
            ws.send_json({"op": "stop"})
            self.assertGreater(self.event(ws, "interrupted")["turn"], first["turn"])
            self.assertTrue(closed.is_set())
            self.assertEqual([m["role"] for m in self.api("history")], ["user"])

            self.say(ws, "还记得我的名字吗？")
            self.event(ws, "delta")
            self.assertIn("晓曦", str(calls[-1]))
            ident = self.api("memories")[0]["id"]
            self.api(f"memories/{ident}", "DELETE")
            release.set()
            self.event(ws, "interrupted")
            self.assertEqual(self.api("memories"), [])

            self.say(ws, "今天聊什么？")
            self.assertEqual(self.event(ws, "delta")["zh"], "我想")
            self.assertEqual(self.event(ws, "delta")["ja"], "分かった。")
            reply = self.event(ws, "done")["message"]
            self.assertEqual((reply["zh"], reply["emotion"]), ("我想到了。", "curious"))
            self.assertNotIn("晓曦", str(calls[-1]))
            self.assertIn("晓曦", str(self.api("history")))
            self.assertEqual([m for m in self.api("history") if m["role"] == "assistant"], [reply])

    def test_memory_controls_and_manual_edit(self):
        rec = self.api("memories", "POST", content="我住在苏州", importance=3)
        updated = self.api(f"memories/{rec['id']}", "PUT", content="我住在杭州", importance=4)
        self.assertEqual(self.api("recall?q=住在哪个城市")[0], updated)
        self.api("preferences", "PUT", **(self.api()["prefs"] | {"use_memory": False}))
        with self.client.websocket_connect("/ws") as ws:
            for text in ("我住在哪个城市？", "我叫小明。"):
                message = self.say(ws, text)
                self.assertEqual(message["saved"], [])
                self.assertEqual(message["recalled"], [])
                self.event(ws, "done")
        self.assertEqual(self.api("memories"), [updated])
        self.api("memories", "DELETE")
        self.assertEqual(self.client.delete(f"/api/memories/{rec['id']}").status_code, 404)

    def test_forget_during_accept_never_sends_stale_prompt(self):
        # Stall the return from the initial WS acknowledgement. A second
        # request can commit a deletion before the inference task is created.
        gate = threading.Event()
        send = self.app.Call.send

        async def stall(call, event, **payload):
            await send(call, event, **payload)
            if event == "accepted":
                await asyncio.to_thread(gate.wait, 5)

        self.enterContext(patch.object(self.app.Call, "send", stall))
        provider = self.enterContext(patch.object(brain, "reply"))
        self.api("connection", "PUT", base="https://test.invalid/v1", model="mock")
        self.api("memories", "POST", content="我叫青木", importance=5)
        with self.client.websocket_connect("/ws") as ws:
            try:
                self.assertIn("我叫青木", self.say(ws, "我叫什么名字？")["recalled"])
                self.api("memories", "DELETE")
            finally:
                gate.set()
            self.event(ws, "interrupted")
        provider.assert_not_called()
        self.assertEqual([m["role"] for m in self.api("history")], ["user"])

    def test_prompt_cutoff_survives_restart_and_blocks_repeated_facts(self):
        requests = []
        answers = iter(("你好，青木。", "你好，松原。", "我不知道。"))

        async def tokens(_, endpoint, payload):
            requests.append(str(payload["messages"]))
            yield f"ZH: {next(answers)}\nJA: こんにちは。"

        self.enterContext(patch.object(brain, "_tokens", tokens))
        self.api("connection", "PUT", base="https://test.invalid/v1", model="mock")

        def chat(text):
            with self.client.websocket_connect("/ws") as ws:
                self.say(ws, text)
                self.event(ws, "delta")
                self.event(ws, "done")

        chat("我叫青木。")
        ident = self.api("memories")[0]["id"]
        self.api(f"memories/{ident}", "PUT", content="我叫松原", importance=5)
        self.boot()
        chat("你知道我叫什么名字吗？")
        self.assertIn("松原", requests[-1])
        self.assertNotIn("青木", requests[-1])
        self.api(f"memories/{ident}", "DELETE")
        self.boot()
        chat("你还记得什么？")
        self.assertEqual(len(requests), 3)
        for name in ("青木", "松原"):
            self.assertIn(name, str(self.api("history")))
            self.assertNotIn(name, requests[-1])

    def test_reminders_and_opt_in_followups(self):
        with self.client.websocket_connect("/ws") as ws:
            self.say(ws, "三分钟后提醒我检查数据。")
            self.assertIn("检查数据", self.event(ws, "done")["message"]["zh"])
        self.api("memories", "POST", content="准备期末考试", kind="goal", importance=4)
        self.boot()
        self.assertEqual(len(self.api()["reminders"]), 1)
        with self.client.websocket_connect("/ws") as ws:
            # Move the scheduler clock only. Leave the event loop and the
            # clock used by TestClient untouched.
            noon = (datetime.now() + timedelta(days=1)).replace(hour=12).timestamp()
            clock = SimpleNamespace(time=lambda: noon, monotonic=lambda: time.monotonic() + 900)
            self.enterContext(patch.object(self.app, "time", clock))
            tick = {"op": "tick", "busy": False, "idle": 900}
            ws.send_json(tick)
            self.assertIn("检查数据", self.event(ws, "reminder")["message"]["zh"])
            self.assertEqual(self.api()["reminders"], [])

            def no_prompt():
                ws.send_json(tick)
                # A subsequent acknowledged message serves as a queue fence.
                ws.send_json({"op": "stop"})
                self.event(ws, "interrupted")

            clock.monotonic = lambda: time.monotonic() + 1350
            no_prompt()
            opts = self.api()["prefs"] | {"proactive": True, "quiet_from": 11, "quiet_to": 13}
            self.api("preferences", "PUT", **opts)
            clock.monotonic = lambda: time.monotonic() + 1800
            no_prompt()
            self.api("preferences", "PUT", **(opts | {"quiet_from": 23, "quiet_to": 8}))
            clock.monotonic = lambda: time.monotonic() + 2700
            ws.send_json(tick)
            message = self.event(ws, "done")["message"]
            self.assertEqual(message["origin"], "proactive")
            self.assertIn("期末考试", message["zh"])
            clock.monotonic = lambda: time.monotonic() + 3600
            no_prompt()
        self.assertEqual([m["origin"] for m in self.api("history")].count("reminder"), 1)

    @unittest.skipUnless(asr.available() and SAMPLE.exists(), "run scripts/setup_asr.py first")
    def test_real_pcm_over_websocket(self):
        with wave.open(str(SAMPLE), "rb") as sample:
            pcm = sample.readframes(sample.getnframes()) + bytes(32000)
        with self.client.websocket_connect("/ws") as ws:
            ws.send_json({"op": "mic", "on": True})
            self.assertTrue(self.event(ws, "mic")["on"])
            for start in range(0, len(pcm), 1280):
                ws.send_bytes(pcm[start:start + 1280])
            ws.send_json({"op": "mic", "on": False})
            events = []
            while True:
                msg = ws.receive_json()
                if msg["event"] == "mic":
                    self.assertFalse(msg["on"])
                    break
                events.append(msg)
            self.assertIn("interrupted", [e["event"] for e in events])
            transcriptions = [e for e in events if e["event"] == "asr"]
            self.assertTrue(any(e["partial"] for e in transcriptions))
            finals = [e["final"] for e in transcriptions if e["final"]]
            self.assertEqual(len(finals), 1)
            self.assertIn("研究感兴趣", finals[0])
            self.assertEqual([e["event"] for e in events if e["event"] != "asr"],
                             ["interrupted", "accepted", "done"])
        history = self.api("history")
        self.assertEqual([(m["origin"], m["zh"]) for m in history], [("mic", finals[0])])
