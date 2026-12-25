"""Install the official k2-fsa/sherpa-onnx CPU recognizer and Silero VAD."""

import shutil
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.asr import FILES, MODEL_DIR, verified


BASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
NAME = "sherpa-onnx-streaming-zipformer-small-ctc-zh-int8-2025-04-01"
ARCHIVE_SHA256 = "b3b309f7ce4a737195fcc6963ea19b0653a7d3401580af5ae0d3e284cbb71f0b"
VAD = "silero_vad.onnx"
ZIPFORMER = {
    **{file: digest for file, (_, digest) in FILES.items() if file != VAD},
    "test_wavs/0.wav": "668bf8df51a10027b84d5d8816a1ce11ae93545538dc05cfe2aa6811d399c250",
}


def download(name: str, sha: str, staging: Path) -> Path:
    print(f"Downloading {name} ...", flush=True)
    path = staging / name
    with urllib.request.urlopen(BASE + name, timeout=90) as response, path.open("wb") as out:
        shutil.copyfileobj(response, out)
    if not verified(path, sha):
        raise ValueError(f"Checksum failed for {name}")
    return path


def install() -> None:
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=MODEL_DIR) as tmp:
        staging = Path(tmp)
        if not all(verified(MODEL_DIR / name, sha) for name, sha in ZIPFORMER.items()):
            archive = download(NAME + ".tar.bz2", ARCHIVE_SHA256, staging)
            # Extract only expected regular files to trusted paths.
            with tarfile.open(archive) as source:
                for name, sha in ZIPFORMER.items():
                    member = source.getmember(f"./{NAME}/{name}")
                    if not member.isfile():
                        raise ValueError(name)
                    path = staging / name
                    path.parent.mkdir(exist_ok=True)
                    with source.extractfile(member) as data, path.open("wb") as out:
                        shutil.copyfileobj(data, out)
                    if not verified(path, sha):
                        raise ValueError(f"Checksum failed for {name}")
            for name in ZIPFORMER:
                target = MODEL_DIR / name
                target.parent.mkdir(exist_ok=True)
                (staging / name).replace(target)
        if not verified(MODEL_DIR / VAD, FILES[VAD][1]):
            download(VAD, FILES[VAD][1], staging).replace(MODEL_DIR / VAD)
    print("Zipformer (zh, int8) + Silero VAD verified.")


if __name__ == "__main__":
    install()
