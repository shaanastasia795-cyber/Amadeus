"""Offline two-pass ASR. Audio is bounded, per microphone and never written to disk."""

from functools import cache
import hashlib
from importlib.util import find_spec
import logging
import os
from pathlib import Path
import re
from threading import Lock


MODEL_DIR = Path(__file__).resolve().parents[1] / "models" / "asr"
FILES = {
    "silero_vad.onnx": (643854, "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6"),
    "x-asr/encoder.int8.onnx": (155278641, "aad87c04ae3a6332f14560f602b830bafa669e6d8f0db9879debc7c5071765c8"),
    "x-asr/decoder.onnx": (11309084, "fd2ac10c5936a1411f7a68e669e8cfec882b17791dd2ca44ab9baf69bb8ab855"),
    "x-asr/joiner.int8.onnx": (2581422, "82e88dad29301e29144565cd3b7347fa163f07ddb30ea60346b7c4c536adf4ba"),
    "x-asr/tokens.txt": (59240, "ad0df596d9cc60c90795409549ccf7d1c4f901bdc060dd6b2b067d9ef2fddfaf"),
    "sensevoice/model.int8.onnx": (239233841, "c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51"),
    "sensevoice/tokens.txt": (315894, "f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc"),
}
RATE = 16000
MIN_SPEECH = 0.256
MIN_SILENCE = 0.960
THRESHOLD = 0.55
PREROLL = int(0.64 * RATE)
MAX_SAMPLES = 30 * RATE
_load_lock = Lock()
_review_lock = Lock()
log = logging.getLogger(__name__)


def available() -> bool:
    """Check sizes only. The first mic activation verifies hashes and loads weights."""
    try:
        return (find_spec("sherpa_onnx") is not None and find_spec("numpy") is not None
                and all((MODEL_DIR / name).stat().st_size == size for name, (size, _) in FILES.items()))
    except OSError:
        return False


def verified(path: Path, digest: str) -> bool:
    if not path.is_file():
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == digest


@cache
def _load():
    if not available() or not all(verified(MODEL_DIR / name, sha) for name, (_, sha) in FILES.items()):
        raise RuntimeError("语音模型缺失或校验失败，请重新解压应用或运行 scripts/setup_asr.py。")
    import sherpa_onnx

    live = MODEL_DIR / "x-asr"
    online = sherpa_onnx.OnlineRecognizer.from_transducer(
        tokens=str(live / "tokens.txt"), encoder=str(live / "encoder.int8.onnx"),
        decoder=str(live / "decoder.onnx"), joiner=str(live / "joiner.int8.onnx"),
        sample_rate=RATE, num_threads=1, provider="cpu",
    )
    final = MODEL_DIR / "sensevoice"
    offline = sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model=str(final / "model.int8.onnx"), tokens=str(final / "tokens.txt"),
        language="zh", use_itn=False, sample_rate=RATE, provider="cpu",
        num_threads=min(4, os.cpu_count() or 1),
    )
    return online, offline


def _text(value: str) -> str:
    # Reject a bare event marker, punctuation or whitespace, but keep short answers.
    clean = re.sub(r"<\|[^|<>]*\|>", "", value).strip()
    return clean if any(c.isalnum() for c in clean) else ""


class Recognizer:
    """Sequential 16 kHz PCM16 mono. Partials are previews; only a final is submitted."""

    def __init__(self):
        with _load_lock:
            self.model, self.reviewer = _load()
        import numpy as np
        import sherpa_onnx

        config = sherpa_onnx.VadModelConfig()
        config.sample_rate = RATE
        config.silero_vad.model = str(MODEL_DIR / "silero_vad.onnx")
        config.silero_vad.threshold = THRESHOLD
        config.silero_vad.min_speech_duration = MIN_SPEECH
        config.silero_vad.min_silence_duration = MIN_SILENCE
        config.silero_vad.max_speech_duration = 28.0
        self.vad = sherpa_onnx.VoiceActivityDetector(config, buffer_size_in_seconds=40)
        self._stream = None
        self._partial = ""
        self._preroll = np.empty(0, dtype=np.float32)
        self._audio = []
        self._samples = 0

    def _decode(self, samples, *, end=False):
        self._stream.accept_waveform(RATE, samples)
        if end:
            self._stream.input_finished()
        while self.model.is_ready(self._stream):
            self.model.decode_stream(self._stream)
            self._partial = _text(self.model.get_result(self._stream))

    def _review(self, audio) -> str:
        with _review_lock:
            stream = self.reviewer.create_stream()
            stream.accept_waveform(RATE, audio)
            self.reviewer.decode_stream(stream)
            result = stream.result
            event = getattr(result, "event", "")
            if event and event not in ("Speech", "<|Speech|>"):
                return ""
            return _text(result.text)

    def _finalize(self) -> str:
        if self._stream is None:
            return ""
        import numpy as np

        try:
            try:
                return self._review(np.concatenate(self._audio))
            except Exception as exc:
                # Do not expose audio or the transcript in diagnostics.
                log.warning("Whole-utterance ASR failed (%s), using streaming result", type(exc).__name__)
                self._decode(np.zeros(8000, dtype=np.float32), end=True)
                return self._partial
        finally:
            self._stream = None
            self._partial = ""
            self._audio.clear()
            self._samples = 0

    def feed(self, pcm: bytes) -> dict[str, str | bool]:
        import numpy as np

        if len(pcm) % 2:
            raise ValueError("16 位 PCM 数据长度必须为偶数")
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
        finals = []
        for offset in range(0, len(samples), 1024):
            block = samples[offset:offset + 1024]
            self.vad.accept_waveform(block)
            if self._stream is None:
                self._preroll = np.concatenate((self._preroll, block))[-PREROLL:]
                if not self.vad.is_speech_detected() and self.vad.empty():
                    continue
                self._stream = self.model.create_stream()
                block = self._preroll
                self._preroll = np.empty(0, dtype=np.float32)
            self._audio.append(block)
            self._samples += len(block)
            self._decode(block)
            if not self.vad.empty():
                self.vad.pop()
            elif self._samples >= MAX_SAMPLES:
                # Defensive limit even if the detector does not report its own endpoint.
                self.vad.reset()
            else:
                continue
            if text := self._finalize():
                finals.append(text)
        return {"partial": self._partial, "final": "，".join(finals), "speech": self._stream is not None}

    def finish(self) -> str:
        """Review a confirmed utterance once when the microphone is explicitly stopped."""
        self.vad.reset()
        self._preroll = self._preroll[:0]
        return self._finalize()
