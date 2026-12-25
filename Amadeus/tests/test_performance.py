"""The streamed response is the single source of timed speech and facial cues."""
import json
from unittest import TestCase
from unittest.mock import patch, AsyncMock

import httpx
from core import brain
from core.voice_profiles import SAMPLE
from core.voice_style import choose_style
import test_integration


class PerformanceTest(TestCase):
    def setUp(self):
        fixture = test_integration.IntegrationTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.client = fixture.client
        self.app = fixture.app
        fixture.api("connection", "PUT", base="https://test.invalid/v1", model="offline")

    def chat(self, *fragments):
        async def tokens(*args, **kwargs):
            for text in fragments:
                yield text
        with patch.object(brain, "_tokens", tokens), self.client.websocket_connect("/ws") as ws:
            ws.send_json({"op":"say","text":"接着说吧。"})
            events = []
            while True:
                event = ws.receive_json()
                self.assertNotEqual(event["event"], "error", event)
                events.append(event)
                if event["event"] == "done":
                    return events, [cue for e in events for cue in e.get("cues", [])]

    def test_stream_keeps_early_sentence_and_corrects_conflicting_mood(self):
        events, cues = self.chat("EMOTION: happy\nZH: 别自作", "主张！\nJA: 勝手に決め",
                                 "ないでよ！\n", "EMOTION: conc", "erned\nZH: 你没事就好。\nJA: 無事でよかった。",
                                 "\nEMOTION: happy\nZH: 太好了！\nJA: やった！")
        self.assertEqual([(c["zh"],c["ja"],c["style"],c["face"]) for c in cues], [
            ("别自作主张！","勝手に決めないでよ！","angry","angry"),
            ("你没事就好。","無事でよかった。","soft","soft"),
            ("太好了！","やった！","bright","smile")])
        self.assertTrue(any(e.get("cues") and e["event"]=="delta" for e in events[:-1]))
        self.assertEqual(events[-1]["message"]["zh"], "别自作主张！你没事就好。太好了！")
        self.assertNotIn("cues", events[-1]["message"])

    def test_wrapped_speech_is_queued_once_and_keeps_its_caption(self):
        events, cues = self.chat("ZH: 请看\n第二行\nJA: Check\n", "this out!\n",
                                 "ZH: 接下来呢？\nJA: 次は？")
        self.assertEqual([(c["zh"], c["ja"]) for c in cues],
                         [("请看 第二行", "Check this out!"), ("接下来呢？", "次は？")])
        self.assertEqual(events[-1]["message"]["ja"], "Check this out!次は？")

    def test_final_mood_tracks_performance_not_wrong_tag(self):
        events, _ = self.chat("EMOTION: happy\nZH: 别胡闹了！\nJA: ふざけるな！")
        self.assertEqual(events[-1]["message"]["emotion"], "angry")
        self.assertEqual(self.app.studio.affect()["mood"], "angry")

    def test_replay_reuses_exact_stream_plan_and_never_resubmits_chat(self):
        events, cues = self.chat("EMOTION: shy\nZH: 等等。\nJA: 待って。\n",
                                 "EMOTION: concerned\nZH: 我在听。\nJA: 聞いているわ。")
        msg = events[-1]["message"]
        before = self.app.studio.get("affect")
        with patch.object(brain, "reply", side_effect=AssertionError("replay requested a new turn")):
            replay = self.client.get(f"/api/playback/{msg['id']}")
            self.assertEqual(replay.status_code, 200)
            self.assertEqual(replay.json(), cues)
            self.assertEqual([c["pose"] for c in cues], ["tie", "open"])
            self.assertEqual(len(self.app.studio.history()), 2)
            self.assertEqual(self.app.studio.get("affect"), before)
            uid = events[0]["message"]["id"]
            self.assertEqual(self.client.get(f"/api/playback/{uid}").status_code, 404)
            self.app.studio.new_session()
            self.assertEqual(self.client.get(f"/api/playback/{msg['id']}").json(), cues)

    def test_quoted_exclamation_is_not_a_sentence_or_anger_cue(self):
        _, cues = self.chat("EMOTION: neutral\nZH: “别胡闹了！”是一种说法。\nJA: 「ふざけるな！",
                            "」という表現です。\nZH: 不是说你。\nJA: あなたのことじゃないよ。")
        self.assertEqual([(c["ja"],c["style"]) for c in cues],
                         [("「ふざけるな！」という表現です。","calm"), ("あなたのことじゃないよ。","calm")])

    def test_old_header_json_unknown_tags_and_long_lines(self):
        _, cues = self.chat("EMOTION: shy\nZH: 等等。再说一遍。\nJA: 待って。もう一度。")
        self.assertEqual([(c["zh"],c["style"]) for c in cues],[("等等。","shy"),("再说一遍。","shy")])
        _, cues = self.chat(json.dumps(dict(emotion="StarEyes", zh="嗯。", ja="あ"*717+"。")))
        self.assertEqual("".join(c["ja"] for c in cues),"あ"*717+"。")
        self.assertTrue(all(len(c["ja"])<=350 and c["style"]=="calm" and c["face"]=="neutral" for c in cues))

    def test_deliberate_emotions_and_chinese_evidence(self):
        _, cues = self.chat(
            "EMOTION: happy\nZH: 我、我才没高兴呢！\nJA: う、嬉しいわけじゃないんだから！\n"
            "EMOTION: happy\nZH: 不许擅自决定！\nJA: 自分だけで決めるな！\n"
            "EMOTION: sad\nZH: 今天有点难熬。\nJA: 今日はちょっとね。\n"
            "EMOTION: curious\nZH: 为什么呢？\nJA: どうして？\n"
            "EMOTION: surprised\nZH: 欸？\nJA: えっ？\n"
            "EMOTION: concerned\nZH: 你别哭。\nJA: 泣かないで。\n"
            "EMOTION: neutral\nZH: 我的眼泪停不下来。\nJA: 涙が止まらない。")
        self.assertEqual([(c["style"],c["face"]) for c in cues], [
            ("defend","blush"),("angry","angry"),("sad","sad"),("calm","doubt"),
            ("calm","startle"),("soft","soft"),("tears","tears")])
        self.assertTrue(all(0 < c["strength"] <= 1 for c in cues))

    def test_no_false_anger_for_negation_or_quote(self):
        self.assertEqual(choose_style("今は怒ってないよ。","angry"), "calm")
        self.assertEqual(choose_style('"ふざけるな！"って言葉です。',"neutral"),"calm")

    def test_fence_arriving_separately_cannot_replay_a_closed_line(self):
        fence = chr(96)*3
        _, cues = self.chat(fence+"txt\nEMOTION: happy\nZH: 太好了！\nJA: やった！\n",fence)
        self.assertEqual([c["ja"] for c in cues],["やった！"])

    def test_direct_anger_vetoes_smile_under_every_model_tag(self):
        from core.voice_style import resolve, MOODS
        for tag in MOODS:
            for ja,zh in [("私は本当に怒っている。","我很生气。"),("怒ってるんだからね！","我生气了！"),
                          ("本当に頭にきた！","我很火大！"),("ひどいわ。","我现在非常生气。"),
                          ("ふざけないで！","别开玩笑了！"),("勝手に決めないでよ！","别自作主张！")]:
                with self.subTest(tag=tag,ja=ja):
                    result=resolve(ja,zh,tag)
                    self.assertEqual((result["style"],result["face"]),("angry","angry"))
        for line in ("怒ってる？","彼女は怒ってる。","怒っているの？","「怒ってる！」という台詞。"):
            self.assertEqual(choose_style(line,"neutral"),"calm")

    def test_negative_and_contradictory_lines_fall_back_conservatively(self):
        from core.voice_style import resolve
        for ja,zh in [("嬉しくない。","一点也不开心。"),("笑えないわ。","我笑不出来。"),
                      ("おめでとう！","我真的生气了！"),("本当に怒ってる！","太好了！")]:
            with self.subTest(ja=ja):
                result = resolve(ja,zh,"happy")
                self.assertEqual((result["style"],result["face"]),("calm","neutral"))

    def test_resolved_style_sent_unchanged_to_worker_and_invalid_rejected(self):
        v = self.app.voice
        v.url="http://127.0.0.1:45678"
        v.secret="test"
        sent=[]
        def handle(request):
            sent.append(json.loads(request.content))
            return httpx.Response(200,content=SAMPLE.read_bytes(),headers={"X-Voice-Style":"angry"})
        client=httpx.AsyncClient
        with patch.object(v,"start",AsyncMock()), patch.object(httpx,"AsyncClient",lambda **kw:client(transport=httpx.MockTransport(handle),**kw)):
            r=self.client.post("/api/voice",json={"text":"確認。","style":"angry"})
            self.assertEqual(r.status_code,200)
            self.assertEqual(sent,[{"text":"確認。","style":"angry"}])
            self.assertEqual(self.client.post("/api/voice",json={"text":"確認。","style":"../bad"}).status_code,422)
            self.assertNotEqual(self.client.post("/api/voice",json={"text":"確認。","style":"soft"}).status_code,200)


class WorldBookTest(TestCase):
    def prompt(self, text, history=(), memories=(), proactive=False):
        return brain._messages(text, list(history), list(memories), {}, proactive)[0]["content"]

    def test_celebration_and_relationship_need_specific_context(self):
        for text in ("我今天太难过了", "错过了面试", "我思考过了", "这次考试不合格",
                     "已经沟通过了", "未被录取", "没有录取", "我没被录取"):
            with self.subTest(text=text):
                self.assertNotIn("【33 ", self.prompt(text))
        self.assertIn("【32 ", self.prompt("我今天太难过了"))
        self.assertIn("【22 ", self.prompt("错过了面试"))
        for text in ("考过了", "通过了", "面试过了", "答辩过了", "合格了！", "被录取了！"):
            with self.subTest(text=text):
                self.assertIn("【33 ", self.prompt(text))
        for text in ("没关系", "没有关系", "因果关系", "我们是什么时候出发？"):
            with self.subTest(text=text):
                self.assertNotIn("【35 ", self.prompt(text))
        for text in ("我们是什么关系？", "你和我是什么关系？", "聊聊我们的关系", "我们还是朋友吗？"):
            with self.subTest(text=text):
                self.assertIn("【35 ", self.prompt(text))
        self.assertNotIn("【41 ", self.prompt("先把它放在一边"))
        self.assertIn("【41 ", self.prompt("一边笑一边哭"))

    def test_ascii_keywords_require_boundaries_in_current_and_prior_context(self):
        for text in ("debug", "buggy", "bug2", "a_bug", "bug_report", "AmadeusXexe"):
            with self.subTest(text=text):
                self.assertNotIn("【23 ", self.prompt(text))
                self.assertNotIn("【23 ", self.prompt("然后呢？", [{"role":"user", "zh":text}]))
        for text in ("BUG!", "一个bug啊", "（ＢＵＧ）", "Amadeus.exe"):
            with self.subTest(text=text):
                self.assertIn("【23 ", self.prompt(text))
        self.assertIn("【23 ", self.prompt("问近况", memories=[dict(kind="goal", content="bug")], proactive=True))
        self.assertNotIn("【23 ", self.prompt("问近况", memories=[dict(kind="goal", content="debug")], proactive=True))

    def test_specific_knowledge_with_limited_followup_and_no_user_text_in_system(self):
        normal = self.prompt("晚安。")
        maho = self.prompt("比屋定真帆和你是什么关系？")
        self.assertNotIn("比屋定真帆", normal)
        self.assertIn("比屋定真帆", maho)
        self.assertIn("真帆さん",maho)
        self.assertIn("比屋定真帆", self.prompt("她呢？", [{"role":"user","zh":"真帆"}]))
        self.assertNotIn("比屋定真帆", self.prompt("讲讲怎么做实验。",[{"role":"user","zh":"真帆"}]))
        self.assertIn("世界线", self.prompt("我说的世界线是怎么回事？"))
        self.assertNotIn("不可复制标记", self.prompt("真帆不可复制标记"))
        self.assertIn("比屋定真帆", self.prompt("问问近况。", memories=[dict(kind="goal",content="想聊比屋定真帆")],proactive=True))
        self.assertLess(len(self.prompt("真帆 父亲 回忆 记忆 模型 研究所 孤独 生日 失眠 学校 恋爱 世界线 岡部"*40)), 4600)
