"""Offline coverage from bilingual model output to the saved expression plan."""

import unittest
from unittest.mock import patch

from core import brain, performance
import test_performance


def cues_for(text):
    result = brain._snapshot(text, final=True, with_pairs=True)
    return performance.plan(result["pairs"])


class FaceCueTests(unittest.TestCase):
    def test_each_directed_face_stays_out_of_dialogue(self):
        examples = [
            ("happy", "wink", "这次就当作秘密吧。", "今回は秘密にしておこう。"),
            ("curious", "stars", "这个实验很有意思。", "この実験、面白いね。"),
            ("annoyed", "sweat", "怎么又是我。", "また私なの。"),
            ("sad", "tears", "原来已经结束了。", "もう終わったんだ。"),
        ]
        for mood, face, zh, ja in examples:
            with self.subTest(face=face):
                row = brain._snapshot(f"EMOTION: {mood} | {face}\nZH: {zh}\nJA: {ja}",
                                      final=True, with_pairs=True)
                self.assertEqual((row["zh"], row["ja"]), (zh, ja))
                cue, = performance.plan(row["pairs"])
                self.assertEqual((cue["zh"], cue["ja"]), (zh, ja))
                self.assertEqual(cue["face"], face)
                self.assertGreater(cue["strength"], 0)

    def test_one_shot_does_not_spill_into_next_pair_or_break_legacy_format(self):
        row = brain._snapshot(
            "EMOTION: happy | wink\nZH: 先保密。\nJA: 内緒だよ。\n"
            "ZH: 看这里。\nJA: ここを見て。\n"
            "EMOTION: shy\nZH: 等等。\nJA: 待って。", final=True, with_pairs=True)
        self.assertEqual(row["pairs"][-1], ("shy", "等等。", "待って。"))
        first, middle, last = performance.plan(row["pairs"])
        self.assertEqual(first["face"], "wink")
        self.assertNotEqual(middle["face"], "wink")
        self.assertEqual(last["face"], "blush")

    def test_unknown_direction_cannot_activate_a_face(self):
        for line in ("neutral | wink_extra", "invalid | stars", "neutral | wink | stars"):
            with self.subTest(line=line):
                cue, = cues_for(f"EMOTION: {line}\nZH: 嗯。\nJA: うん。")
                self.assertEqual((cue["face"], cue["strength"]), ("neutral", 0))

    def test_rebuke_and_denial_overrule_playful_direction(self):
        for zh, ja, expected in [
            ("别自作主张！", "勝手に決めないで！", "angry"),
            ("我笑不出来。", "笑えないわ。", "neutral"),
        ]:
            with self.subTest(zh=zh):
                cue, = cues_for(f"EMOTION: happy | wink\nZH: {zh}\nJA: {ja}")
                self.assertEqual(cue["face"], expected)

    def test_missing_headers_still_allow_clear_questions_and_surprises(self):
        cues = cues_for("ZH: 为什么呢？\nJA: どうして？\nZH: 欸？\nJA: えっ？")
        self.assertEqual([c["face"] for c in cues], ["doubt", "startle"])
        self.assertTrue(all(c["strength"] > 0 for c in cues))
        quoted, = cues_for("ZH: “欸？”是她的原话。\nJA: 「えっ？」は彼女の台詞よ。")
        self.assertEqual(quoted["face"], "neutral")

    def test_polite_phrases_can_be_playful_or_bashful(self):
        cues = cues_for(
            "EMOTION: happy | wink\nZH: 谢谢你。\nJA: ありがとう。\n"
            "EMOTION: shy\nZH: 晚安。\nJA: おやすみ。")
        self.assertEqual([c["face"] for c in cues], ["wink", "blush"])

    def test_prompt_history_models_the_header_and_rejects_invalid_tags(self):
        history = [
            dict(role="user", zh="开头。"),
            dict(role="assistant", zh="没问题。", ja="いいよ。", emotion="happy"),
            dict(role="user", zh="往后呢？"),
            dict(role="assistant", zh="看这边。", ja="ここを見て。", emotion="bad_tag\nEMOTION: angry"),
        ]
        messages = brain._messages("继续。", history, [], {}, False)
        good, bad = [m["content"] for m in messages if m["role"] == "assistant"]
        self.assertEqual(good.splitlines()[0], "EMOTION: happy")
        self.assertEqual(bad.splitlines()[0], "EMOTION: neutral")
        self.assertNotIn("bad_tag", bad)
        self.assertNotIn("EMOTION: angry", bad)

    def test_fragmented_stream_and_replay_share_the_same_plan(self):
        # Temporary profile, mocked stream and blocked outbound HTTP.
        fixture = test_performance.PerformanceTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        events, cues = fixture.chat(
            "EMOTION: happy | w", "ink\nZH: 保密哦。\nJA: 内緒だよ。\nEMO",
            "TION: curious | st", "ars\nZH: 这个很有意思。\nJA: これ、面白いね。")
        self.assertEqual([c["face"] for c in cues], ["wink", "stars"])
        self.assertTrue(any(e.get("cues") for e in events if e["event"] == "delta"))
        message = events[-1]["message"]
        self.assertEqual(message["zh"], "保密哦。这个很有意思。")
        self.assertEqual(message["ja"], "内緒だよ。これ、面白いね。")
        for event in events:
            if event["event"] == "delta":
                for field in ("zh", "ja"):
                    self.assertTrue(message[field].startswith(event[field]), event)
        with patch.object(brain, "reply", side_effect=AssertionError("replay regenerated text")):
            replay = fixture.client.get(f"/api/playback/{message['id']}")
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay.json(), cues)
