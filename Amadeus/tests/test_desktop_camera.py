"""A single synthetic JPEG passes through the real desktop pipe to a loopback provider."""
import base64
from http.server import ThreadingHTTPServer
import json
import threading
import unittest

from core.vision import PREFIX
import test_desktop_engine
from test_memory_pipeline import LocalProvider
from test_vision import FRAME


def large_frame():
    # Two valid JPEG comment segments exceed the former 100,000-character IPC cap.
    raw = base64.b64decode(FRAME.removeprefix(PREFIX))
    comment = b"\xff\xfe" + (50002).to_bytes(2, "big") + b"x" * 50000
    return PREFIX + base64.b64encode(raw[:2] + comment * 2 + raw[2:]).decode("ascii")


class DesktopCameraTest(unittest.TestCase):
    def test_frame_is_only_sent_with_its_turn_and_while_provider_matches(self):
        mock = ThreadingHTTPServer(("127.0.0.1", 0), LocalProvider)
        mock.received = []
        threading.Thread(target=mock.serve_forever, daemon=True).start()
        self.addCleanup(mock.server_close)
        self.addCleanup(mock.shutdown)
        pipe = test_desktop_engine.DesktopEngineTest()
        self.addCleanup(pipe.doCleanups)
        pipe.setUp()
        pipe.start()

        def api(route, data=None):
            pipe.send("request", id=4, path="/api/" + route, method="GET" if data is None else "PUT",
                      body=json.dumps(data) if data is not None else None)
            return pipe.response(4)

        def say(text, **extra):
            pipe.send("op", data=dict(op="say", text=text, **extra))
            accepted = pipe.event("accepted")
            self.assertEqual(accepted["message"]["zh"], text)
            self.assertNotIn(PREFIX, json.dumps(accepted))
            self.assertEqual(pipe.event("delta")["attached"], "camera" in extra)
            pipe.event("done")

        base = f"http://127.0.0.1:{mock.server_port}"
        api("connection", dict(model="vision", base=base))
        provider = api("state")["brain"]["provider"]
        frame = large_frame()
        lab = dict(mode="lab", light="amber", shot="home", x=1.03, y=1.14, h=1.36,
                   yaw=.365, pitch=-.215, fov=57, aspect=1.3)
        say("看一下我这边的环境。", camera=frame, provider=provider, lab=lab)
        self.assertEqual(len(mock.received), 1)
        messages = mock.received[0]["messages"]
        self.assertEqual(messages[-1]["role"], "user")
        parts = messages[-1]["content"]
        self.assertIsInstance(parts, list)
        self.assertIn("看一下我这边的环境。", next(p["text"] for p in parts if p["type"] == "text"))
        images = [p["image_url"]["url"] for p in parts if p["type"] == "image_url"]
        self.assertTrue(images == [frame], "expected exactly one copy of the current camera frame")
        self.assertNotIn(PREFIX, json.dumps(messages[:-1]))
        self.assertIn("当前 Lab 光照为夕照", messages[0]["content"])

        say("刚才的话题呢？")
        self.assertEqual(len(mock.received), 2)
        self.assertNotIn(PREFIX, json.dumps(mock.received[1]))
        history = api("history")
        self.assertNotIn(PREFIX, json.dumps(history))

        api("connection", dict(model="different", base=base))
        pipe.send("op", data=dict(op="say", text="不要发送到新模型。", camera=frame, provider=provider))
        self.assertTrue(pipe.event("error")["stop_camera"])
        self.assertEqual(api("history"), history)
        pipe.stop()
        self.assertEqual(len(mock.received), 2)
        databases = list(pipe.home.rglob("*.sqlite3*"))
        self.assertTrue(databases)
        for path in databases:
            self.assertFalse(PREFIX.encode() in path.read_bytes(), path.name)
