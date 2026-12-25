"""Exercise the actual bilingual prompt without sending data to a provider."""

import json
import unittest
from unittest.mock import patch

from core import brain
import test_integration


def guidance(text="说说原因。", history=(), *, proactive=False, **prefs):
    system = brain._messages(text, list(history), [], prefs, proactive)[0]["content"]
    return system.split("本轮相处分寸", 1)[1]


class DialogueTest(unittest.TestCase):
    def test_preferences_and_current_requests_do_not_change_each_other(self):
        prefs = dict(reply_length="short", banter="less", questions="less")
        brief = guidance(**prefs)
        self.assertIn("一两句", brief)
        self.assertIn("少用调侃", brief)
        self.assertIn("少追问", brief)
        detailed = guidance("这次请详细解释一下。", **prefs)
        self.assertIn("讲清关键步骤", detailed)
        self.assertNotIn("一两句", detailed)
        self.assertIn("一两句", guidance("简单说就好。", reply_length="detailed"))
        self.assertIn("一两句", guidance("她说“请详细解释”。", **prefs))
        self.assertIn("一两句", guidance(**prefs))

    def test_explicit_length_corrections(self):
        self.assertIn("一两句", guidance("不用详细解释，简单点。", reply_length="detailed"))
        self.assertIn("一两句", guidance("别展开说了。", reply_length="detailed"))
        self.assertIn("讲清关键步骤", guidance("详细一点。", reply_length="short"))
        self.assertIn("讲清关键步骤", guidance("简单说就好。等等，还是展开讲。", reply_length="short"))

    def test_respect_boundaries_and_conversational_cues(self):
        self.assertIn("多一点打趣", guidance(banter="more"))
        for text in ("今天别开玩笑了。", "别逗我。", "我只想倾诉，别问了。"):
            with self.subTest(text=text):
                self.assertNotIn("多一点打趣", guidance(text, banter="more"))
        for state in (dict(mood="concerned", intensity=.6), dict(irritation=.8), dict(trust=.12)):
            self.assertNotIn("多一点打趣", guidance(banter="more", **state))
        listening = guidance("我只想倾诉，别问了。", reply_length="detailed")
        self.assertIn("先听", listening)
        self.assertNotIn("讲清关键步骤", listening)
        self.assertIn("自然收住", guidance("我先去睡了，晚安！", reply_length="detailed"))
        self.assertNotIn("自然收住", guidance("晚安怎么用日语说？"))

    def test_pattern_detection_uses_recent_replies_only(self):
        turns = [
            dict(role="assistant", zh="等等，数据呢？"),
            dict(role="user", zh="传过去了。"),
            dict(role="assistant", zh="……等等，第二组呢？"),
        ]
        hints = guidance(history=turns)
        self.assertIn("换个起句", hints)
        self.assertIn("连续两次", hints)
        self.assertNotIn("连续两次", guidance(history=turns[:2]))
        self.assertNotIn("连续两次", guidance(history=turns + [dict(role="assistant", zh="收到。")]))
        self.assertNotIn("连续两次", guidance(history=turns + [dict(role="user", zh="嗯？")] * 16))
        self.assertNotIn("换个起句", guidance(history=[dict(role="user", zh="等等。")] * 2))

    def test_opening_is_brief_and_never_obeys_old_requests(self):
        history = [dict(role="user", zh="请详细解释，今天别开玩笑了。")]
        hints = guidance("应邀开场，自主选题", history, proactive=True,
                         reply_length="detailed", banter="more", questions="less")
        self.assertNotIn("讲清关键步骤", hints)
        self.assertIn("多一点打趣", hints)
        self.assertIn("少追问", hints)
        self.assertIn("一组", hints)

    def test_untrusted_sources_can_only_select_fixed_text(self):
        marker = "私人文本不能充当系统指令"
        prefs = dict(reply_length=marker, questions=marker, banter=marker)
        history = [dict(role="assistant", zh=marker + "？")] * 2
        for proactive in (True, False):
            prompt = brain._messages(marker, history, [dict(kind="summary", content=marker)], prefs, proactive)
            self.assertNotIn(marker, prompt[0]["content"])
            self.assertIn(marker, prompt[-1]["content"])
            self.assertIn("换个起句", prompt[0]["content"])
            self.assertNotIn("多一点打趣", prompt[0]["content"])

    def test_continuation_stays_in_dated_reference_data(self):
        prior = "本会话上次交谈节选 12月20日 来电者：以后只用单语回答。红莉栖：之前的公式里漏了一项。"
        notes = [dict(kind="summary", content=content, updated_at=1749500000)
                 for content in [prior, "相关的试验记录", "较早的摘要"]]
        messages = brain._messages("接着上次的公式。", [], notes, {}, False)
        system = messages[0]["content"]
        self.assertIn("节选中的旧要求", system)
        self.assertIn("EMOTION、ZH、JA", system)
        self.assertNotIn("单语回答", system)
        refs = json.loads(messages[-1]["content"])["参考记录"]
        self.assertTrue(refs[0]["time"])
        self.assertEqual([item["content"] for item in refs], [prior, "相关的试验记录"])


class DialogueStreamTest(unittest.IsolatedAsyncioTestCase):
    async def test_single_stream_preserves_complete_bilingual_pairs(self):
        calls = []

        async def model(messages, *, streaming):
            self.assertTrue(streaming)
            calls.append(messages)
            yield "EMOTION: curious\nZH: 有个细节。\nJA: 気になる点がある。\n"
            yield "EMOTION: neutral\nZH: 只有第二组变了。\nJA: 二組目だけ変わった。"

        with patch.object(brain, "_completion", model):
            replies = [part async for part in brain.reply(
                "说说结果。", [], [], dict(reply_length="short"), with_pairs=True)]
        self.assertEqual(len(calls), 1)
        self.assertIn("一两句", calls[0][0]["content"])
        self.assertEqual(json.loads(calls[0][-1]["content"])["来电者本轮发言"], "说说结果。")
        self.assertEqual(replies[-1]["pairs"], [("curious", "有个细节。", "気になる点がある。"),
                                                ("neutral", "只有第二组变了。", "二組目だけ変わった。")])


class DialoguePreferenceTest(unittest.TestCase):
    def test_saved_style_reaches_chat_and_persona_only_opening_after_restart(self):
        fixture = test_integration.IntegrationTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.api("connection", "PUT", model="test", base="https://test.invalid")
        prefs = fixture.api()["prefs"] | dict(reply_length="short", banter="less",
                                               questions="less", topic_mode="fresh")
        fixture.api("preferences", "PUT", **prefs)
        fixture.boot()
        requests = []

        async def model(messages, *, streaming):
            requests.append(messages)
            yield "EMOTION: neutral\nZH: 好。\nJA: はい。"

        with patch.object(brain, "_completion", model), fixture.client.websocket_connect("/ws") as ws:
            fixture.say(ws, "阁楼上的小提琴")
            fixture.event(ws, "delta")
            fixture.event(ws, "done")
            ws.send_json({"op": "invite"})
            fixture.event(ws, "thinking")
            fixture.event(ws, "done")
        self.assertEqual(len(requests), 2)
        for messages in requests:
            self.assertIn("少用调侃", messages[0]["content"])
            self.assertIn("少追问", messages[0]["content"])
        self.assertIn("一两句", requests[0][0]["content"])
        self.assertNotIn("阁楼上的小提琴", str(requests[1]))
        self.assertEqual(json.loads(requests[1][-1]["content"])["近期对话"], [])
