"""Exercise the actual microphone protocol with the model's Mandarin fixture."""

import unittest
import wave
from unittest.mock import patch

from core import asr


SAMPLE = asr.MODEL_DIR / "test_wavs" / "0.wav"


class CapabilityTest(unittest.TestCase):
    def test_missing_files(self):
        with patch.object(asr, "MODEL_DIR", SAMPLE.parent / "uninstalled"):
            self.assertFalse(asr.available())


@unittest.skipUnless(asr.available() and SAMPLE.is_file(), "run scripts/setup_asr.py first")
class RecognitionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with wave.open(str(SAMPLE), "rb") as sample:
            assert (sample.getframerate(), sample.getnchannels(), sample.getsampwidth()) == (16000, 1, 2)
            cls.audio = sample.readframes(sample.getnframes())

    def test_incremental_speech_and_two_turns(self):
        mic = asr.Recognizer()
        for chunk in (1280, 2048):
            data = self.audio + bytes(32000)
            events = [mic.feed(data[p:p + chunk]) for p in range(0, len(data), chunk)]
            self.assertTrue(any(e["speech"] for e in events))
            self.assertTrue(any("介绍" in e["partial"] for e in events))
            finals = [e["final"] for e in events if e["final"]]
            self.assertEqual(len(finals), 1, finals)
            self.assertIn("介绍", finals[0])
            self.assertIn("研究感兴趣", finals[0])
            self.assertFalse(events[-1]["speech"])
        self.assertEqual(mic.finish(), "")

    def _recognize(self, mic, data):
        audio = data + bytes(asr.RATE * 3)
        return [mic.feed(audio[i:i+1280]) for i in range(0, len(audio), 1280)]

    def test_partial_does_not_override_review_and_no_audio_is_retained(self):
        mic = asr.Recognizer()
        with patch.object(mic, "_review", return_value="复核文本") as review:
            events = self._recognize(mic, self.audio)
        self.assertTrue(any(e["partial"] for e in events))
        self.assertEqual([e["final"] for e in events if e["final"]], ["复核文本"])
        self.assertEqual(review.call_count, 1)
        self.assertGreater(len(review.call_args.args[0]), 4 * asr.RATE)
        self.assertFalse(mic._audio)
        self.assertEqual(mic.finish(), "")

    def test_blank_review_is_rejected_and_unavailable_inference_falls_back(self):
        mic = asr.Recognizer()
        with patch.object(mic, "_review", return_value=""):
            self.assertFalse(any(e["final"] for e in self._recognize(mic, self.audio)))
        with patch.object(mic, "_review", side_effect=RuntimeError("private recording")), \
                self.assertLogs(asr.log, level="WARNING") as logs:
            events = self._recognize(mic, self.audio)
        self.assertNotIn("private recording", str(logs.output))
        self.assertIn("介绍", "".join(e["final"] for e in events))
        self.assertEqual(mic.finish(), "")

    def test_rejects_short_clip_and_keeps_normal_pauses_together(self):
        mic = asr.Recognizer()
        self.assertFalse(any(e["speech"] or e["final"] for e in
                             self._recognize(mic, self.audio[:asr.RATE])))
        cut = 1650 * 32
        paused = self.audio[:cut] + bytes(600 * 32) + self.audio[cut:]
        finals = [e["final"] for e in self._recognize(mic, paused) if e["final"]]
        self.assertEqual(len(finals), 1)
        self.assertIn("介绍", finals[0])
        self.assertIn("研究感兴趣", finals[0])

    def test_marker_and_noise_cannot_become_a_message(self):
        self.assertEqual(asr._text("<|zh|><|NEUTRAL|><|Speech|>……"), "")
        self.assertEqual(asr._text("<|zh|> 好 "), "好")
        self.assertEqual(asr._text("0"), "0")

    def test_long_unbroken_capture_has_a_hard_limit(self):
        mic = asr.Recognizer()
        with patch.object(asr, "MAX_SAMPLES", asr.RATE), \
                patch.object(mic, "_review", return_value="分段") as review:
            self._recognize(mic, self.audio)
        self.assertGreater(review.call_count, 1)
        for call in review.call_args_list:
            self.assertLessEqual(len(call.args[0]), asr.RATE + 1024)

    def test_mic_stop_flush_and_session_isolation(self):
        mic, other = asr.Recognizer(), asr.Recognizer()
        self.assertTrue(mic.feed(self.audio[:160000])["speech"])
        self.assertEqual(other.feed(bytes(64000)), {"speech": False, "partial": "", "final": ""})
        self.assertIn("研究感兴趣", mic.finish())
        self.assertEqual(mic.finish(), "")
        with self.assertRaises(ValueError):
            mic.feed(b"x")
