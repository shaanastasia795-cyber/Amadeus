"""Camera transport tests use a one-pixel JPEG from a blank browser canvas."""
import base64
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx

from core import brain, vision
import test_integration

FRAME = (
    "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAYEBQYFBAYGBQYHBwYIChAKCgkJChQODwwQFxQYG"
    "BcUFhYaHSUfGhsjHBYWICwgIyYnKSopGR8tMC0oMCUoKSj/2wBDAQcHBwoIChMKChMoGhYaKCgoKCgoKCgoKCgoKCgoKCgoK"
    "CgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCj/wAARCAABAAEDASIAAhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAAA"
    "Aj/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/8QAFAEBAAAAAAAAAAAAAAAAAAAAAP/EABQRAQAAAAAAAAAAAAAAAAAAAAD/2gAMA"
    "wEAAhEDEQA/AJUAB//Z"
)


class FrameTest(unittest.TestCase):
    def test_only_small_inline_jpeg(self):
        self.assertTrue(vision.valid_frame(FRAME))
        for invalid in (False, {}, [], "https://example.invalid/photo.jpg", FRAME[:-4], FRAME + "\n",
                        vision.PREFIX + "AA==", vision.PREFIX + "A" * vision.MAX_URL, vision.PREFIX + "汉字"):
            self.assertFalse(vision.valid_frame(invalid))

    def test_bogus_dimensions_and_broken_markers(self):
        raw = base64.b64decode(FRAME.split(",")[1])
        pos = raw.index(b"\xff\xc0")
        for offset, value in ((2, 0), (5, 0), (7, 961), (5, 65535)):
            damaged = raw[:pos + offset] + value.to_bytes(2, "big") + raw[pos + offset + 2:]
            self.assertFalse(vision.valid_frame(vision.PREFIX + base64.b64encode(damaged).decode()))

    def test_only_the_current_user_can_supply_an_image(self):
        history = [{"role": "user", "zh": "等一下", "camera": FRAME}]
        current = brain._messages("我手里是什么？", history, [], {}, False, camera=FRAME)
        self.assertEqual([m["role"] for m in current], ["system", "user"])
        self.assertIn("等一下", current[-1]["content"][0]["text"])
        self.assertIn("我手里是什么？", current[-1]["content"][0]["text"])
        self.assertEqual(current[-1]["content"][1], {"type": "image_url", "image_url": {"url": FRAME}})
        for proactive in (False, True):
            messages = brain._messages("看得见吗？", history, [], {}, proactive,
                                       camera=FRAME if proactive else None, lab=dict(mode="call", light="amber"))
            self.assertIn("本轮没有来电者的摄像头画面", messages[0]["content"])
            self.assertIn("夕照", messages[0]["content"])
            self.assertNotIn(vision.PREFIX, str(messages))
            self.assertIsInstance(messages[-1]["content"], str)


class CameraCall(unittest.TestCase):
    def setUp(self):
        fixture = test_integration.IntegrationTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.fixture = fixture
        state = fixture.api("connection", "PUT", base="https://example.invalid", model="vision")
        self.view = dict(provider=state["brain"]["provider"], camera=FRAME, lab=dict(mode="call", light="night"))
        self.requests = []
        self.reject = False

        async def transport(_, request):
            self.requests.append(json.loads(request.content))
            if self.reject:
                return httpx.Response(400, text="image_url unsupported. private detail")
            return httpx.Response(200, json={"choices": [{"message": {"content": "ZH: 嗯。\nJA: うん。"}}]})

        self.enterContext(patch.object(httpx.AsyncHTTPTransport, "handle_async_request", transport))
        self.enterContext(patch.object(brain, "_system_proxy", return_value=None))
        self.ws = self.enterContext(fixture.client.websocket_connect("/ws"))

    def event(self, name):
        return self.fixture.event(self.ws, name)

    def test_invalid_frames_and_provider_rejections(self):
        self.ws.send_json(dict(op="say", text="看看", **(self.view | {"camera": "https://example.invalid/image"})))
        self.event("accepted")
        self.assertTrue(self.event("error")["stop_camera"])
        self.assertFalse(self.requests)
        self.reject = True
        self.ws.send_json(dict(op="say", text="这是什么", **self.view))
        self.event("accepted")
        error = self.event("error")
        self.assertTrue(error["stop_camera"])
        self.assertIn("支持图片输入", error["detail"])
        self.assertNotIn("private", str(error))
        self.assertEqual(len(self.requests), 1)
        self.reject = False
        self.fixture.say(self.ws, "现在呢")
        self.event("delta")
        self.event("done")
        self.assertNotIn(vision.PREFIX, str(self.requests[-1]))

    def test_local_commands_and_invited_opening_never_forward_camera(self):
        self.ws.send_json(dict(op="say", text="三分钟后提醒我喝水", **self.view))
        self.assertFalse(self.event("accepted")["want_view"])
        self.event("done")
        self.assertFalse(self.requests)
        self.ws.send_json(dict(op="invite", **self.view))
        self.event("thinking")
        self.event("done")
        self.assertEqual(len(self.requests), 1)
        self.assertIn("当前 Lab 光照为深夜", str(self.requests[0]))
        self.assertNotIn(vision.PREFIX, str(self.requests))

    def test_camera_session_does_not_cross_tabs(self):
        self.fixture.api("session", "POST")
        self.ws.send_json(dict(op="say", text="旧标签的消息", **self.view))
        self.assertTrue(self.event("error")["stop_camera"])
        self.assertFalse(self.requests)
        self.assertFalse(self.fixture.api("history"))

    def test_mic_only_accepts_one_view_for_the_matching_turn(self):
        recognizer = SimpleNamespace(
            feed=lambda _: dict(speech=False, partial="", final="看看我的桌子"),
            finish=lambda: "我手上是什么",
        )
        self.enterContext(patch.object(self.fixture.app.asr, "Recognizer", return_value=recognizer))
        self.ws.send_json(dict(op="mic", on=True, with_view=True))
        self.event("mic")
        self.ws.send_bytes(bytes(640))
        self.event("asr")
        first = self.event("accepted")
        self.assertTrue(first["want_view"])
        self.ws.send_json(dict(op="stop"))
        self.event("interrupted")
        self.ws.send_json(dict(op="mic", on=False))
        self.event("mic")
        second = self.event("accepted")
        self.assertTrue(second["want_view"])
        self.ws.send_json(dict(op="view", turn=first["turn"], camera="expired"))
        self.ws.send_json(dict(op="view", turn=second["turn"], **self.view))
        self.ws.send_json(dict(op="view", turn=second["turn"], camera="duplicate"))
        self.assertTrue(self.event("delta")["attached"])
        self.event("done")
        self.assertEqual(len(self.requests), 1)
        messages = self.requests[0]["messages"]
        self.assertIn("通话近景", messages[0]["content"])
        self.assertEqual(messages[-1]["content"][-1]["image_url"]["url"], FRAME)
        self.assertNotIn(vision.PREFIX, str(self.fixture.api("history")))
