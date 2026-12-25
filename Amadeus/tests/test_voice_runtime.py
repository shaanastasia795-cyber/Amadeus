"""Exercise runtime selection without starting a voice process or loading weights."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from core import voice, voice_profiles


class VoiceRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.exe = self.base / "release"
        self.sibling = self.exe / "GPT-SoVITS"
        self.source = self.base / "GPT-SoVITS"
        self.legacy = self.base / "legacy"
        self.assets = self.base / "assets"
        self.decoder = "GPT_SoVITS/pretrained_models/gsv-v5-pretrained/s2Gv5dev.pth"
        self.vocoder = "GPT_SoVITS/pretrained_models/gsv-v5-pretrained/vocoder.pth"
        self.enterContext(patch.dict(os.environ, AMADEUS_EXE_DIR=str(self.exe), AMADEUS_GSV_HOME=""))
        self.enterContext(patch.multiple(voice, ROOT=self.base / "Amadeus",
                                         LEGACY_HOME=self.legacy, ASSETS=self.assets))
        self.enterContext(patch.object(voice, "manifest", return_value={
            "gpt": {"base": {"path": "base.ckpt"}},
            "profiles": {"calm": {"ref_audio_path": "ref.wav"}},
            "sovits": {"runtime_path": self.decoder},
        }))
        self.assets.mkdir()
        (self.assets / "base.ckpt").touch()
        (self.assets / "ref.wav").touch()

    def install(self, base):
        for name in ("runtime/python.exe", "tools/portable_runtime.py", self.decoder, self.vocoder):
            path = base / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()

    def test_explicit_invalid_override_never_falls_back(self):
        self.install(self.sibling)
        self.install(self.source)
        self.install(self.legacy)
        override = self.base / "explicit"
        os.environ["AMADEUS_GSV_HOME"] = str(override)
        worker = voice.Voice(self.base)
        self.assertEqual(worker.home, override)
        self.assertEqual(worker.state(), "missing")
        self.install(override)
        self.assertTrue(worker.installed())

    def test_only_complete_candidates_count_in_priority_order(self):
        for home in (self.legacy, self.source, self.sibling):
            self.install(home)
            worker = voice.Voice(self.base)
            self.assertEqual(worker.home, home)
            self.assertTrue(worker.installed())
        (self.sibling / self.vocoder).unlink()
        self.assertEqual(voice.Voice(self.base).home, self.source)
        (self.source / "tools/portable_runtime.py").unlink()
        (self.source / "api_v2.py").touch()
        self.assertEqual(voice.Voice(self.base).home, self.legacy)
        (self.legacy / self.decoder).unlink()
        worker = voice.Voice(self.base)
        self.assertIsNone(worker.home)
        self.assertEqual(worker.state(), "missing")

    def test_source_mode_without_exe_directory(self):
        del os.environ["AMADEUS_EXE_DIR"]
        self.install(self.source)
        self.assertEqual(voice.Voice(self.base).home, self.source)
        (self.assets / "ref.wav").unlink()
        self.assertFalse(voice.Voice(self.base).installed())


class VoiceSeedTests(unittest.TestCase):
    def test_live_requests_draw_independent_seeds(self):
        with patch("secrets.randbelow", side_effect=[0, 2**31 - 2]):
            seeds = [voice_profiles.parameters("テスト", "calm")[1]["seed"] for _ in range(2)]
        self.assertEqual(seeds, [1, 2**31 - 1])

    def test_explicit_seed_including_zero_is_preserved(self):
        for seed in (0, 1729, 1024):
            first = voice_profiles.parameters("テスト", "calm", seed=seed)
            self.assertEqual(first[1]["seed"], seed)
            self.assertEqual(first, voice_profiles.parameters("テスト", "calm", seed=seed))
