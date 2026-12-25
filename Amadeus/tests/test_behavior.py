"""Exercise the shared cue plan and the two time scales of relationship and mood."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import brain
from core.performance import plan
from core.studio import Studio, BASELINE, adjust


class BehaviorTest(unittest.TestCase):
    def test_poses_follow_corrected_speech_and_not_incoming_tags(self):
        cues = plan([("happy", "别自作主张！", "勝手に決めないで！"),
                     ("angry", "别勉强自己。", "無理しないで。"),
                     ("neutral", "又是这个话题？", "またその話？"),
                     ("shy", "等等。", "待って。"),
                     ("curious", "为什么？", "どうして？"),
                     ("happy", "太好了！", "やった！"),
                     ("unknown", "嗯。", "うん。")])
        self.assertEqual([c["pose"] for c in cues],
                         ["crossed", "open", "sigh", "tie", "hip", "hip", None])
        self.assertTrue(all(0 <= c["linger"] <= 6 for c in cues))
        self.assertEqual(cues[-1]["linger"], 0)

    def test_relationship_modulates_expression_but_preserves_direct_evidence(self):
        near = dict(BASELINE, trust=.95, warmth=.9, familiarity=.99)
        lines = [("concerned", "你没事就好。", "無事でよかった。"), ("happy", "不许胡闹了！", "ふざけるな！")]
        close, distant = plan(lines, near), plan(lines, BASELINE)
        self.assertGreater(close[0]["strength"], distant[0]["strength"])
        self.assertGreater(close[0]["linger"], distant[0]["linger"])
        for c in (close[1], distant[1]):
            self.assertEqual((c["style"], c["face"], c["pose"]), ("angry", "angry", "crossed"))
        annoyed = [("annoyed", "唉。", "やれやれ。")]
        self.assertGreater(plan(annoyed, dict(near, irritation=.85))[0]["strength"],
                           plan(annoyed, near)[0]["strength"])

    def test_persistent_mood_decays_across_small_talk_and_restarts(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Studio(Path(directory)/"test.db")
            with patch("core.studio.time.time", return_value=1000):
                store.accept("今天忙吗？", "keyboard")
                store.finish("别胡闹了！", "ふざけるな！", "angry")
            initial = store.affect(1000)
            self.assertEqual(initial["mood"], "angry")
            after = Studio(store.path).affect(1010)
            self.assertLess(after["intensity"], initial["intensity"])
            next_turn = adjust(after, 1012, "嗯，我在听。")
            self.assertEqual(next_turn["mood"], "angry")
            self.assertLess(next_turn["intensity"], after["intensity"])
            self.assertEqual(adjust(next_turn, 1013, "我很难受")["mood"], "concerned")
            self.assertEqual(adjust(next_turn, 1013, "对不起")["mood"], "happy")
            recovered = adjust(next_turn, 2200)
            self.assertEqual((recovered["mood"], recovered["intensity"]), ("neutral", 0))
            self.assertEqual(recovered["familiarity"], next_turn["familiarity"])
            store.new_session()
            self.assertEqual(store.affect(1001)["mood"], "neutral")
            self.assertGreater(store.affect(1001)["familiarity"], 0)
            store.erase()
            self.assertEqual(store.affect(1001)["familiarity"], 0)

    def test_old_state_negations_third_party_and_expressions_of_distress(self):
        legacy = dict(BASELINE, mood="sad", updated=120)
        legacy.pop("intensity", None)
        self.assertGreater(adjust(legacy, 122)["intensity"], 0)
        for text in ("我不是笨蛋", "他说“你这个笨蛋”。", "我没说你是笨蛋", "我不讨厌你", "同学骂我蠢货"):
            with self.subTest(text=text):
                self.assertEqual(adjust(BASELINE, 501, text)["irritation"], 0)
        self.assertEqual(adjust(BASELINE, 501, "谢谢你，我今天压力很大。")["mood"], "concerned")

    def test_relationship_and_residual_mood_are_grounded_in_prompt(self):
        def system(state):
            return brain._messages("嗯。", [], [], state, False)[0]["content"]
        close = dict(BASELINE, trust=.9, familiarity=.9, mood="shy", intensity=.5)
        self.assertIn("已经熟悉", system(close))
        self.assertIn("仍有些难为情", system(close))
        self.assertNotIn("仍有些难为情", system(adjust(close, 3600)))
        self.assertNotIn("已经熟悉", system(BASELINE))

    def test_legacy_utterances_reconstruct_without_model_and_erase_clears_plans(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Studio(Path(directory)/"sample.db")
            m = store.log("assistant", "别胡闹了！", "ふざけるな！", "happy")
            self.assertEqual(store.playback(m["id"])[0]["pose"], "crossed")
            with self.assertRaises(KeyError):
                store.playback(store.log("user", "不应朗读", "テスト")["id"])
            plan0 = plan([("shy", "等等。", "待って。")])
            saved = store.finish("等等。", "待って。", "shy", cues=plan0)
            store.erase()
            with store.db() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM message_playback").fetchone()[0], 0)
            with self.assertRaises(KeyError):
                store.playback(saved["id"])
