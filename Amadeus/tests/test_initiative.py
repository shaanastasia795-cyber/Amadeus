"""Proactive contact is optional, bounded and never a synthetic user turn."""
import asyncio
from datetime import datetime, timedelta
import json
import os
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from core import brain
from core.studio import Studio, DEFAULTS
import test_integration


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.store = Studio(Path(folder) / "call.db")
        self.noon = (datetime.now() + timedelta(days=1)).replace(hour=12, minute=0).timestamp()
        self.prefs = dict(DEFAULTS, proactive=True, idle=10, cooldown=1, daily_limit=2)
        self.store.put("prefs", self.prefs)

    def test_model_selects_subject_while_offline_requires_a_real_memory(self):
        s, now = self.store, self.noon
        s.memory.add("明天去医院做体检", kind="goal", importance=5)
        first = s.memory.add("我喜欢红茶", kind="preference")
        s.memory.add("我喜欢绿茶", kind="preference", importance=2)
        self.assertEqual(s.next_topic(now, 100)["id"], first["id"])
        s.mark_topic(first["id"], now)
        s.put("last_user", now + 5)
        self.assertEqual(s.next_topic(now + 65, 100, online=True), {"mode":"mixed"})
        self.assertIn("绿茶", s.next_topic(now + 65, 100)["content"])
        s.put("prefs", dict(self.prefs, topic_mode="memory"))
        self.assertIn("绿茶", s.next_topic(now + 65, 100)["content"])
        s.put("prefs", dict(self.prefs, use_memory=False, topic_mode="memory"))
        self.assertIsNone(s.next_topic(now + 65, 100))
        s.put("prefs", dict(self.prefs, use_memory=False))
        self.assertIsNone(s.next_topic(now + 65, 100))
        self.assertEqual(s.next_topic(now + 65, 100, online=True), {"mode":"mixed"})
        s.put("prefs", dict(self.prefs, topic_mode="fresh"))
        self.assertEqual(s.next_topic(now + 65, 100, online=True), {"mode":"fresh"})
        self.assertIsNone(s.next_topic(now + 65, 100))

    def test_due_event_preempts_auto_selection_without_early_or_duplicate_followup(self):
        s, now = self.store, self.noon
        row = s.memory.add("准备期末考试", kind="goal")
        with s.db() as db:
            db.execute("UPDATE memories SET follow_at=?", (now,))
        self.assertIsNone(s.next_topic(now - 100, 100))
        self.assertEqual(s.opening_context({"mode":"mixed"}, now - 100), ([], []))
        s.mark_topic(999, now - 90)
        s.put("last_user", now - 70)
        self.assertEqual(s.next_topic(now, 100, online=True)["id"], row["id"])
        s.mark_topic(row["id"], now)
        s.put("last_user", now + 1)
        self.assertEqual(s.next_topic(now + 80, 100, online=True), {"mode":"mixed"})
        self.assertEqual(s.opening_context({"mode":"mixed"}, now + 80), ([], []))

    def test_quiet_hours_pause_background_and_legacy_opt_in(self):
        s, noon = self.store, self.noon
        self.assertFalse(s.next_topic(noon, 9, online=True))
        self.assertFalse(s.next_topic(noon, 100, background=True, online=True))
        self.assertFalse(s.next_topic(noon - 9*3600, 100, online=True))
        s.put("prefs", dict(self.prefs, background=True))
        self.assertTrue(s.next_topic(noon, 100, background=True, online=True))
        s.snooze(True, noon)
        self.assertFalse(Studio(s.path).next_topic(noon + 3599, 100, online=True))
        self.assertTrue(Studio(s.path).next_topic(noon + 3600, 100, online=True))
        s.put("prefs", {"proactive": True})
        self.assertEqual(s.prefs()["topic_mode"], "memory")
        self.assertFalse(s.next_topic(noon, 300))
        s.erase()
        self.assertFalse(s.prefs()["proactive"])
        self.assertFalse(s.get("paused_until"))

    def test_pause_by_text_leaves_an_explicit_reminder_intact(self):
        s = self.store
        now = time.time()
        s.add_reminder("休息一下", now + 20)
        self.assertIn("一小时", s.accept("先别打扰我。", "keyboard")["notice"])
        self.assertGreater(s.initiative(now)["paused_until"], now + 3500)
        self.assertEqual(s.due(now + 21)["origin"], "reminder")
        self.assertIn("取消暂停", s.accept("恢复主动联系", "mic")["notice"])
        self.assertFalse(s.initiative(now)["paused_until"])

    def test_context_is_scoped_to_live_sources_current_session_and_settings(self):
        s, now = self.store, time.time()
        s.log("user", "旧会话的河岸")
        s.new_session()
        s.log("user", "我喜欢观察彗星。")
        s.log("assistant", "之前聊过的望远镜呢？", origin="invited")
        s.log("user", "请保密，我的密码是1234。")
        s.log("assistant", "绝不能带回的答复")
        s.memory.add("我喜欢观察行星", kind="preference")
        s.memory.add("我觉得望远镜很有意思", kind="self")
        s.memory.add("我们第一次讨论过天体观测", kind="relationship")
        s.memory.add("我住在秋叶原", kind="fact")
        s.memory.add("明天去面试", kind="goal")
        s.memory.add("我明天去医院复查", kind="episode")
        now += 1
        topic = s.invited_topic(now, online=True)
        history, memories = s.opening_context(topic, now)
        self.assertEqual(len(history), 2)
        self.assertEqual({m["kind"] for m in memories}, {"preference", "relationship", "self"})
        prompt = brain._messages("应邀开场，自主选题", history, memories, s.affect(), True)
        data = json.loads(prompt[-1]["content"])
        self.assertIn("彗星", str(data["近期对话"]))
        self.assertIn("望远镜", str(data["近期已用开场"]))
        for word in ("旧会话", "1234", "绝不能", "秋叶原", "面试", "医院", "source_text", "session"):
            self.assertNotIn(word, str(data))
        s.put("prefs", dict(self.prefs, use_memory=False))
        self.assertEqual(s.opening_context(topic, now), (history, []))
        s.barrier()
        self.assertEqual(s.opening_context(topic, now), ([], []))
        self.assertEqual(s.previous_openings(), [])
        s.put("prefs", self.prefs)
        s.new_session()
        self.assertEqual(s.opening_context(topic, now)[0], [])
        self.assertEqual(len(s.opening_context(topic, now)[1]), 3)


class ContactTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.fixture = test_integration.IntegrationTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.app = self.fixture.app
        self.s = self.app.studio
        self.events = []
        self.call = self.app.Call(SimpleNamespace(send_json=AsyncMock(side_effect=self.events.append)))
        self.now = (datetime.now() + timedelta(days=1)).replace(hour=12, minute=0).timestamp()
        self.clock = SimpleNamespace(time=lambda: self.now, monotonic=lambda: self.now)
        self.enterContext(patch.object(self.app, "time", self.clock))
        self.prefs = dict(DEFAULTS, proactive=True, idle=10, cooldown=1, daily_limit=2)
        self.s.put("prefs", self.prefs)

    async def tick(self, **extra):
        await self.call.tick(dict(idle=1000, busy=False) | extra)
        if self.call.task:
            await self.call.task

    async def test_new_topic_replay_restart_no_reply_quota_and_next_day(self):
        answers = iter([("那张照片是从哪拍的？","どこで撮ったの？"),
                        ("这份数据很奇怪。","変なデータね。"), ("今天过得怎么样？","今日はどうだった？")])
        async def reply(*args, **kwargs):
            zh, ja = next(answers)
            yield dict(zh=zh, ja=ja, emotion="curious")
        self.enterContext(patch.object(brain, "configured", return_value=True))
        self.enterContext(patch.object(brain, "reply", side_effect=reply))
        await self.tick()
        msg = self.events[-1]["message"]
        self.assertEqual((msg["role"],msg["origin"]), ("assistant","proactive"))
        self.assertTrue(self.events[-1]["cues"])
        self.assertEqual(self.s.playback(msg["id"]), self.events[-1]["cues"])
        self.assertEqual(self.s.history(), [msg])
        self.assertFalse(self.s.memory.list())
        self.assertTrue(Studio(self.s.path).initiative(self.now)["waiting"])
        self.now += 90
        await self.tick()
        self.assertEqual(len(self.s.history()), 1)
        self.s.put("last_user", self.now)
        self.now += 11
        await self.tick()
        self.assertNotEqual(self.s.history()[-1]["zh"], msg["zh"])
        self.s.put("last_user", self.now + 1)
        self.now += 120
        await self.tick()
        self.assertEqual(self.s.initiative(self.now)["today"], 2)
        self.assertEqual(len(self.s.history()), 2)
        self.now += 86400
        await self.tick()
        self.assertEqual(len(self.s.history()), 3)
        self.assertEqual(self.s.initiative(self.now)["today"], 1)

    async def test_invitation_is_explicit_and_never_spends_automatic_quota(self):
        self.s.put("prefs", dict(self.prefs, proactive=False))
        self.s.snooze(True, self.now)
        self.s.memory.add("我喜欢红茶", kind="preference")
        await self.call.receive({"op":"invite"})
        msg = self.events[-1]["message"]
        self.assertEqual((msg["role"],msg["origin"]), ("assistant","invited"))
        self.assertFalse(self.s.prefs()["proactive"])
        self.assertEqual(self.s.initiative(self.now)["today"], 0)
        self.assertEqual(self.s.history(), [msg])
        self.assertFalse(self.s.get("last_user"))

    async def test_no_offline_bank_or_artificial_history_when_there_is_no_context(self):
        await self.tick()
        self.assertFalse(self.events)
        await self.call.receive({"op":"invite"})
        self.assertEqual(self.events[-1]["event"], "interrupted")
        self.assertIn("API", self.events[-1]["detail"])
        self.assertFalse(self.s.history())
        self.assertIsNone(self.s.get("last_prompt"))

    async def test_unseeded_invitation_and_duplicate_suppression(self):
        prompts = []
        async def model(messages, **kwargs):
            prompts.append(messages)
            yield "EMOTION: curious\nZH: 你对这次实验的变量怎么看？\nJA: 今回の実験の変数、どう思う？"
        with patch.object(brain, "configured", return_value=True), patch.object(brain, "_completion", side_effect=model):
            for _ in range(2):
                await self.call.receive({"op":"invite"})
                await self.call.task
        first = json.loads(prompts[0][-1]["content"])
        self.assertEqual(first, {"开场方式":"应邀开场，自主选题", "参考记录":[], "近期对话":[], "近期已用开场":[]})
        self.assertIn("由你决定", prompts[0][0]["content"])
        self.assertIn("你对这次实验", prompts[1][-1]["content"])
        self.assertEqual(self.events[-1]["event"], "interrupted")
        self.assertEqual(len(self.s.history()), 1)

    async def test_memory_changed_during_generation_is_not_spoken(self):
        note = self.s.memory.add("我喜欢攀岩", kind="preference")
        async def model(messages, **kwargs):
            self.assertIn("攀岩", messages[-1]["content"])
            self.s.memory.delete(note["id"])
            yield "EMOTION: curious\nZH: 想聊攀岩吗？\nJA: クライミングの話、する？"
        with patch.object(brain, "configured", return_value=True), patch.object(brain, "_completion", side_effect=model):
            await self.call.receive({"op":"invite"})
            await self.call.task
        self.assertEqual(self.events[-1]["event"], "interrupted")
        self.assertFalse(self.s.history())

    async def test_persona_only_provider_failure_never_posts_or_retries_immediately(self):
        self.s.memory.add("我叫青木")
        self.s.log("user","我喜欢摄影")
        self.s.put("prefs", dict(self.prefs, background=True, topic_mode="fresh"))
        async def bad(*args, **kwargs):
            self.assertTrue(kwargs["proactive"])
            self.assertEqual(args[1:3], ([], []))
            self.assertNotIn("青木", str(args))
            yield {"zh":"中断的半句","ja":"","emotion":"neutral"}
            raise brain.BrainError("offline")
        with patch.object(brain, "configured", return_value=True), patch.object(brain, "reply", side_effect=bad) as model:
            await self.tick(background=True)
            self.now += 120
            await self.tick(background=True)
        model.assert_called_once()
        self.assertEqual([e["event"] for e in self.events], ["thinking","interrupted"])
        self.assertTrue(self.events[0]["background"])
        self.assertEqual([m["role"] for m in self.s.history()], ["user"])
        self.assertFalse(self.s.initiative(self.now)["waiting"])
        self.assertGreater(self.s.initiative(self.now)["retry_after"], self.now)

    async def test_online_opening_is_one_complete_pair_and_continues_as_assistant(self):
        self.s.memory.add("准备期末考试", kind="goal")
        self.s.memory.add("我喜欢红茶", kind="preference")
        self.s.log("user", "最近的一条私人对话")
        self.s.log("user", "我想了解海马体的工作原理。")
        calls = []
        async def tokens(messages, **kwargs):
            calls.append(messages)
            yield "EMOTION: curious\nZH: 期末考试"
            yield "准备得怎么样了？\nJA: 期末試験の準備はどう？\n"
            yield "EMOTION: happy\nZH: 第二个问题。\nJA: 次の質問。"
        with patch.object(brain, "configured", return_value=True), patch.object(brain, "_completion", side_effect=tokens):
            await self.tick()
            self.assertEqual([e["event"] for e in self.events], ["thinking","done"])
            msg = self.events[-1]["message"]
            self.assertEqual(msg["zh"], "期末考试准备得怎么样了？")
            self.assertEqual(self.s.playback(msg["id"]), self.events[-1]["cues"])
            self.assertIn("红茶", calls[0][-1]["content"])
            self.assertIn("脑科学、记忆和遗忘", calls[0][0]["content"])
            self.assertNotIn("私人对话", str(calls[0]))
            payload = json.loads(calls[0][-1]["content"])
            self.assertNotIn("话题提示", payload)
            self.assertEqual(payload["开场方式"], "自主选题")
            self.assertIn("准备期末考试", str(payload["参考记录"]))
            self.assertIn("海马体", str(payload["近期对话"]))
            await self.call.ask("差不多了。", "keyboard")
            await self.call.task
            self.assertEqual(calls[-1][-2]["role"], "assistant")
            self.assertIn(msg["zh"], calls[-1][-2]["content"])

    async def test_background_tab_does_not_preempt_foreground_or_wrong_session(self):
        self.s.put("prefs", dict(self.prefs, background=True))
        self.s.memory.add("我喜欢绿茶", kind="preference")
        other = self.app.Call(self.call.ws)
        await other.tick({"busy":True, "idle":0})
        await self.tick(background=True)
        self.assertFalse(self.events)
        self.now += 15
        await self.tick(background=True, session="old")
        self.assertFalse(self.events)
        other.task = asyncio.create_task(asyncio.sleep(100))
        try:
            await self.tick(background=True)
            self.assertFalse(self.events)
        finally:
            await other.cancel()
        self.now += 30
        await self.tick(background=True)
        self.assertEqual(self.events[-1]["message"]["origin"], "proactive")

    async def test_recheck_consent_before_request(self):
        async def on_event(event):
            self.events.append(event)
            if event["event"] == "thinking":
                self.s.put("prefs", dict(self.prefs, proactive=False))
        self.call.ws.send_json.side_effect = on_event
        with patch.object(brain, "configured", return_value=True), patch.object(brain, "reply") as model:
            await self.tick()
            model.assert_not_called()
        self.assertEqual(self.events[-1]["event"], "interrupted")
        self.assertFalse(self.s.history())

    async def test_midstream_pause_or_draft_discards_opening(self):
        for action in ("pause","draft","speech","session"):
            self.s.snooze(False, self.now)
            self.now += 180
            entered, release = asyncio.Event(), asyncio.Event()
            async def model(*args, **kwargs):
                entered.set()
                await release.wait()
                yield {"zh":"在吗？","ja":"いる？","emotion":"curious"}
            with patch.object(brain, "configured", return_value=True), patch.object(brain, "reply", side_effect=model):
                await self.call.tick({"idle":300,"busy":False})
                await asyncio.wait_for(entered.wait(), 2)
                if action == "pause":
                    self.s.snooze(True, self.now)
                elif action == "draft":
                    await self.call.receive({"op":"defer"})
                elif action == "speech":
                    self.s.accept("嗯。", "keyboard", defer_recall=True)
                else:
                    self.s.new_session()
                release.set()
                if self.call.task:
                    await self.call.task
                self.assertEqual(self.events[-1]["event"], "interrupted")
                self.assertFalse(self.s.get("last_prompt"))
                self.assertFalse(any(m["origin"]=="proactive" for m in self.s.history()))


class PreferenceTests(unittest.TestCase):
    def setUp(self):
        self.fx = test_integration.IntegrationTests()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()

    def test_restarting_with_a_new_endpoint_requires_new_opt_in(self):
        fx = self.fx
        opts = dict(fx.api()["prefs"], proactive=True, background=True)
        fx.api("preferences", "PUT", **opts)
        with patch.dict(os.environ, AMADEUS_API_BASE="http://127.0.0.1:12345", AMADEUS_MODEL="mock"):
            fx.boot()
            self.assertFalse(fx.api()["prefs"]["proactive"])
            authorized = fx.api("preferences", "PUT", **opts)
            fx.boot()
            self.assertTrue(fx.api()["prefs"]["proactive"])
            os.environ["AMADEUS_MODEL"] = "changed"
            fx.boot()
            self.assertFalse(fx.api()["prefs"]["proactive"])
            stale = dict(opts, expected_version=authorized["prefs_version"])
            self.assertEqual(fx.client.put("/api/preferences", json=stale).status_code, 400)
            self.assertFalse(fx.api()["prefs"]["background"])

    def test_invalid_topic_or_daily_limit_and_pause_reset(self):
        fx = self.fx
        for wrong in ({"topic_mode":"other"}, {"daily_limit":11}, {"daily_limit":0}):
            self.assertEqual(fx.client.put("/api/preferences", json=DEFAULTS | wrong).status_code, 422)
        fx.api("preferences", "PUT", **dict(DEFAULTS, proactive=True))
        fx.api("proactive/snooze", "POST", paused=True)
        fx.boot()
        self.assertTrue(fx.api()["initiative"]["paused_until"])
        self.assertFalse(fx.api("data","DELETE")["initiative"]["paused_until"])
