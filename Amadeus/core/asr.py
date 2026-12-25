"""Local Mandarin ASR. One Recognizer per microphone, one shared CPU model."""

import hashlib
from functools import cache
from importlib.util import find_spec
from pathlib import Path
from threading import Lock


MODEL_DIR = Path(__file__).resolve().parents[1] / "models" / "asr"
FILES = {
    "model.int8.onnx": (26342340, "68c9c943840f7d9cf3e8a4970ba50f404feb5277f611fa82b7e72267786fa84a"),
    "tokens.txt": (13366, "6fed8c6c248516f38e7faa19404b57413e8ce259f1cbc1fa4aebc86eac32fdfd"),
    "silero_vad.onnx": (643854, "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6"),
}
RATE = 16000
_load_lock = Lock()


def available() -> bool:
    """Cheap capability check for the UI. Do not load ONNX until mic activation."""
    try:
        return (
            find_spec("sherpa_onnx") is not None
            and find_spec("numpy") is not None
            and all((MODEL_DIR / name).stat().st_size == size for name, (size, _) in FILES.items())
        )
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
        raise RuntimeError("请检查 sherpa-onnx 和 numpy，并运行 scripts/setup_asr.py 修复语音模型。")
    import sherpa_onnx

    return sherpa_onnx.OnlineRecognizer.from_zipformer2_ctc(
        tokens=str(MODEL_DIR / "tokens.txt"),
        model=str(MODEL_DIR / "model.int8.onnx"),
        sample_rate=RATE,
        num_threads=1,
        provider="cpu",
    )


class Recognizer:
    """Feed continuous S16LE mono PCM at 16 kHz, including pauses.

    Each input frame should contain about 20–80 ms. After a final, the
    recognizer stays ready for another utterance. Calls must be sequential.
    """

    def __init__(self):
        with _load_lock:
            self.model = _load()
        import numpy as np
        import sherpa_onnx

        config = sherpa_onnx.VadModelConfig()
        config.sample_rate = RATE
        config.silero_vad.model = str(MODEL_DIR / "silero_vad.onnx")
        config.silero_vad.min_speech_duration = 0.096
        config.silero_vad.min_silence_duration = 0.512
        config.silero_vad.max_speech_duration = 30.0
        self.vad = sherpa_onnx.VoiceActivityDetector(config, buffer_size_in_seconds=40)
        self._stream = None
        self._partial = ""
        self._preroll = np.empty(0, dtype=np.float32)

    def _decode(self, samples, *, end=False) -> str:
        self._stream.accept_waveform(RATE, samples)
        if end:
            self._stream.input_finished()
        while self.model.is_ready(self._stream):
            self.model.decode_stream(self._stream)
            self._partial = self.model.get_result(self._stream)
        return self._partial

    def _finalize(self) -> str:
        if self._stream is None:
            return ""
        import numpy as np

        # Flush one 640 ms encoder block plus right context, even on mic stop.
        text = self._decode(np.zeros(12800, dtype=np.float32), end=True)
        self._stream = None
        self._partial = ""
        return text

    def feed(self, pcm: bytes) -> dict[str, str | bool]:
        import numpy as np

        if len(pcm) % 2:
            raise ValueError("16 位 PCM 数据长度必须为偶数")
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
        finals = []
        # Split larger packets so VAD boundaries never discard a following clause.
        for offset in range(0, len(samples), 1024):
            block = samples[offset:offset + 1024]
            self.vad.accept_waveform(block)
            if self._stream is None:
                # Preserve the onset while Silero confirms speech. During long
                # silences only VAD runs and no decoder history accumulates.
                self._preroll = np.concatenate((self._preroll, block))[-RATE // 2:]
                if self.vad.is_speech_detected() or not self.vad.empty():
                    self._stream = self.model.create_stream()
                    self._decode(self._preroll)
                    self._preroll = np.empty(0, dtype=np.float32)
            else:
                self._decode(block)
            if not self.vad.empty():
                self.vad.pop()
                if text := self._finalize():
                    finals.append(text)
        return {"partial": self._partial, "final": "，".join(finals), "speech": self._stream is not None}

    def finish(self) -> str:
        """Flush a confirmed utterance when the user explicitly stops the mic."""
        self.vad.reset()
        self._preroll = self._preroll[:0]
        return self._finalize()
