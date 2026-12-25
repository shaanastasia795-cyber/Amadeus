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

    def test_mic_stop_flush_and_session_isolation(self):
        mic, other = asr.Recognizer(), asr.Recognizer()
        self.assertTrue(mic.feed(self.audio[:160000])["speech"])
        self.assertEqual(other.feed(bytes(64000)), {"speech": False, "partial": "", "final": ""})
        self.assertIn("研究感兴趣", mic.finish())
        self.assertEqual(mic.finish(), "")
        with self.assertRaises(ValueError):
            mic.feed(b"x")
