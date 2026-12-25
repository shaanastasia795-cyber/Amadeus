"""Long gaps, explicit session switches and opt-ins in an isolated profile."""
import os
import time
import unittest
from unittest.mock import Mock, patch

from core import brain
import test_integration


class ContinuityTests(unittest.TestCase):
    def setUp(self):
        self.fx = test_integration.IntegrationTests()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()
        self.api = self.fx.api
        self.api("connection", "PUT", model="test", base="https://test.invalid")
        self.store = self.fx.app.studio
        self.prompts = []

        async def tokens(client, endpoint, payload):
            self.prompts.append(payload["messages"])
            yield "EMOTION: neutral\nZH: 说到这里。\nJA: ここまで。"

        self.enterContext(patch.object(brain, "_tokens", tokens))

    def save(self, **updates):
        return self.api("preferences", "PUT", **(self.api()["prefs"] | updates))

    def chat(self, text="接着聊吧"):
        with self.fx.client.websocket_connect("/ws") as ws:
            self.fx.say(ws, text)
            self.fx.event(ws, "delta")
            self.fx.event(ws, "done")
        return self.prompts[-1]

    def old(self, user, answer, days=3):
        stamp = time.time() - days * 86400
        self.store.log("user", user, origin="keyboard", now=stamp)
        self.store.log("assistant", answer, origin="chat", now=stamp+1)

    def test_explicit_resume_after_restart_keeps_each_transcript_separate(self):
        self.save(continuity=True)
        self.old("苔藓图谱还差两页。", "先看蕨类旁边的标记。")
        original = self.api()["session"]
        current = self.api("session", "POST")["session"]
        self.assertNotIn("苔藓", str(self.chat("松鼠在窗台。")))
        self.assertEqual(self.api("session/resume", "POST", session=original,
                                  expected_session=current)["session"], original)
        self.fx.boot()
        request = self.chat()
        self.assertIn("苔藓图谱", str(request[1:]))
        self.assertIn("蕨类", str(request[1:]))
        self.assertNotIn("苔藓", str(request[0]))
        self.assertNotIn("松鼠", str(request))
        self.assertEqual(len(self.api("history")), 4)
        self.assertEqual(len(self.api(f"history?session={current}")), 2)
        self.assertEqual(self.api("sessions")[0]["session"], original)
        self.assertEqual(self.fx.client.post("/api/session/resume", json=dict(
            session=current, expected_session=current)).status_code, 400)
        self.assertEqual(self.fx.client.post("/api/session/resume", json=dict(
            session="0"*32, expected_session=original)).status_code, 404)

    def test_disabled_by_default_and_bounded(self):
        self.old("手绘星图", "按经度排序")
        self.assertFalse(self.api()["prefs"]["continuity"])
        self.assertNotIn("手绘星图", str(self.chat()))
        self.save(continuity=True)
        self.api("session", "POST")
        self.old("古早会话", "很久以前", 34)
        self.assertNotIn("古早会话", str(self.chat()))
        self.api("session", "POST")
        self.old("最初的话题", "第一段")
        self.old("手绘星图第二版", "按纬度排序")
        self.old("手绘星图第三版", "标出彗星")
        request = str(self.chat())
        self.assertNotIn("最初的话题", request)
        self.assertIn("手绘星图第三版", request)
        self.assertNotIn("手绘星图", str(self.chat()))

    def test_protect_private_pairs_and_forget_cutoff(self):
        self.save(continuity=True)
        self.old("黑胶唱片的纹路", "可以用放大镜观察")
        self.old("别记这件事，旧胶卷", "胶卷收在格子里")
        self.old("密码是abc", "应该去换锁")
        request = str(self.chat())
        self.assertIn("黑胶唱片", request)
        for fragment in ("旧胶卷", "格子里", "abc", "换锁"):
            self.assertNotIn(fragment, request)
        self.api("memories", "DELETE")
        self.fx.boot()
        self.assertNotIn("黑胶唱片", str(self.chat()))

    def test_style_and_opt_in_persistence_and_provider_change(self):
        self.save(reply_length="short", banter="less", questions="less", continuity=True, reflect=True)
        self.fx.boot()
        prefs = self.api()["prefs"]
        self.assertEqual((prefs["reply_length"], prefs["banter"], prefs["questions"]), ("short","less","less"))
        self.assertTrue(prefs["continuity"] and prefs["reflect"])
        self.assertEqual(self.fx.client.put("/api/preferences", json=prefs | {"banter":"arbitrary"}).status_code, 422)
        with patch.dict(os.environ, AMADEUS_MODEL="new"):
            self.fx.boot()
            prefs = self.api()["prefs"]
            self.assertFalse(prefs["reflect"] or prefs["continuity"])
            self.assertEqual(prefs["reply_length"], "short")
        reset = self.api("data", "DELETE")["prefs"]
        self.assertEqual(reset["reply_length"], "auto")

    def test_stale_window_cannot_send_or_enable_capture(self):
        target = self.api()["brain"]["provider"]
        self.api("session", "POST")
        with self.fx.client.websocket_connect("/ws") as ws:
            for op in ("mic", "invite", "say"):
                ws.send_json(dict(op=op, target=target, on=True, text="过期草稿"))
                if op == "mic":
                    self.assertFalse(self.fx.event(ws, "mic")["on"])
                err = self.fx.event(ws, "error")
                self.assertTrue(err["stale"])
                if op == "say":
                    self.assertEqual(err["unsent"], "过期草稿")
        self.assertEqual(self.api("history"), [])
        self.assertEqual(self.prompts, [])

    def test_leaving_capture_discards_unfinished_utterance(self):
        recorder = Mock()
        recorder.finish.return_value = "不能交给另一个会话"
        self.enterContext(patch.object(self.fx.app.asr, "Recognizer", return_value=recorder))
        with self.fx.client.websocket_connect("/ws") as ws:
            ws.send_json(dict(op="mic", on=True, target=self.api()["brain"]["provider"]))
            self.assertTrue(self.fx.event(ws, "mic")["on"])
            ws.send_json(dict(op="mic", on=False, discard=True))
            self.assertFalse(self.fx.event(ws, "mic")["on"])
        recorder.finish.assert_not_called()
        self.assertEqual(self.api("history"), [])

    def test_ambiguous_overlapping_turns_are_not_paired(self):
        self.save(continuity=True)
        stamp = time.time()-3*86400
        for role, text in (("user","不要记这件事"), ("user","聊点别的"),
                           ("assistant","红色信封放在暗格里"), ("assistant","好啊")):
            self.store.log(role, text, origin="chat" if role=="assistant" else "keyboard", now=stamp)
        self.assertNotIn("红色信封", str(self.chat()))

    def test_provider_cutoff_after_full_reset(self):
        self.api("data","DELETE")
        self.store.log("user","旧服务上的蓝鲸", origin="keyboard")
        with patch.dict(os.environ, AMADEUS_MODEL="new"):
            self.fx.boot()
            self.assertNotIn("蓝鲸", str(self.chat()))

    def test_broken_config_keeps_history_and_starts_offline(self):
        self.store.log("user", "历史记录")
        self.fx.app.api_file.write_text('{"incomplete":', encoding="utf8")
        with patch.dict(os.environ, AMADEUS_MODEL="", AMADEUS_API_BASE="", AMADEUS_API_KEY=""):
            self.fx.boot()
            self.assertTrue(self.api()["brain"]["config_error"])
            self.assertFalse(self.api()["brain"]["configured"])
            self.assertEqual(self.api("history")[0]["zh"], "历史记录")
            self.assertEqual(self.fx.app.api_file.read_text(), '{"incomplete":')

    def test_paginated_sessions_ordered_by_last_message_with_original_title(self):
        for i in range(36):
            self.store.log("user", f"话题{i}")
            self.store.log("assistant", "回复")
            self.store.new_session()
        first = self.api("sessions?limit=30")
        last = self.api(f"sessions?limit=30&before={first[-1]['last_id']}")
        self.assertEqual([x["title"] for x in first+last], [f"话题{i}" for i in reversed(range(36))])
        self.assertEqual(self.fx.client.get("/api/memories?limit=999999999").status_code, 422)
