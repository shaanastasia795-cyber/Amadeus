"""Offline line routing and conservative handling of intense speech."""

import unittest

from core.voice_style import choose_style


class TestVoiceStyle(unittest.TestCase):
    def test_dialogue_defaults(self):
        for tag, profile in {
            "neutral": "calm", "curious": "calm", "happy": "bright", "shy": "shy",
            "annoyed": "dry", "concerned": "soft", "surprised": "calm", "unknown": "calm",
        }.items():
            with self.subTest(tag=tag):
                self.assertEqual(choose_style("もう一度、言ってくれる？", tag), profile)

    def test_line_can_override_expression(self):
        for line, tag, profile in [
            ("勝手に決めないでよ！", "annoyed", "angry"),
            ("ふざけるな！", "neutral", "angry"),
            ("別に、あんたのために買ってきたわけじゃないから。", "shy", "defend"),
            ("う、嬉しいわけじゃないんだから！", "happy", "defend"),
            ("う、嬉しいよ。", "shy", "shy"),
            ("ちょ、ちょっと、そんなに近くで見ないでよ。", "surprised", "shy"),
            ("明日からは、ここに来ても、誰もいないのね。", "concerned", "sad"),
            ("よく聞いて。", "annoyed", "stern"),
            ("はあ、またその話？", "neutral", "dry"),
            ("やった！", "surprised", "bright"),
            ("もう頑張らなくていいよ。", "neutral", "soft"),
            ("ちょっと待って、二回とも同じ電池で測ったの？", "curious", "calm"),
            ("「ふざけるな！」という表現です。", "neutral", "calm"),
            ("悲しい映画を見たの？", "curious", "calm"),
        ]:
            with self.subTest(line=line):
                self.assertEqual(choose_style(line, tag), profile)

    def test_tears_need_direct_or_explicit_evidence(self):
        self.assertEqual(choose_style("ありがとう。", "tears"), "tears")
        self.assertEqual(choose_style("ごめん……涙が止まらない。", "neutral"), "tears")
        for line in ("泣かないで。", "涙が止まらないの？", "涙が止まらない映画よ。",
                     "お願い、あと少しだけ、そばにいて。", "とても寂しい。"):
            with self.subTest(line=line):
                self.assertNotEqual(choose_style(line, "concerned"), "tears")
