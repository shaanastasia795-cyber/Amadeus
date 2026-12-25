"""Install or verify X-ASR, SenseVoiceSmall, Silero VAD and the ASR test clip.

A verified installation can be rerun without network access. For an air-gapped
install, put the original archives and silero_vad.onnx in one directory and
pass --offline --cache-dir DIR. Only the test clip uses the old Zipformer tar.
"""

import argparse
import shutil
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.asr import FILES, MODEL_DIR, verified


BASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
VAD = "silero_vad.onnx"
SAMPLE = "test_wavs/0.wav"
SAMPLE_INFO = (179646, "668bf8df51a10027b84d5d8816a1ce11ae93545538dc05cfe2aa6811d399c250")
# Archive directory, archive SHA-256, installation directory, allowed members.
ARCHIVES = (
    (
        "sherpa-onnx-x-asr-160ms-streaming-zipformer-transducer-zh-en-int8-2026-06-05",
        "bdf2c0f2474d34bf479871b0f298c74a6f6bf15f24a492dc5401aa3041811915",
        "x-asr/",
        ("encoder.int8.onnx", "decoder.onnx", "joiner.int8.onnx", "tokens.txt"),
    ),
    (
        "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17",
        "7d1efa2138a65b0b488df37f8b89e3d91a60676e416f515b952358d83dfd347e",
        "sensevoice/",
        ("model.int8.onnx", "tokens.txt"),
    ),
    (
        "sherpa-onnx-streaming-zipformer-small-ctc-zh-int8-2025-04-01",
        "b3b309f7ce4a737195fcc6963ea19b0653a7d3401580af5ae0d3e284cbb71f0b",
        "",
        (SAMPLE,),
    ),
)


def check(path: Path, info: tuple[int, str]) -> bool:
    size, digest = info
    return path.is_file() and path.stat().st_size == size and verified(path, digest)


def extract(archive: Path, members: dict[str, str], staging: Path, expected: dict) -> None:
    # Never let a tar member choose the destination. Some older archives use ./.
    pending = members.copy()
    with tarfile.open(archive, "r|bz2") as source:
        for member in source:
            name = pending.pop(member.name.removeprefix("./"), None)
            if name is None:
                continue
            if not member.isfile() or member.size != expected[name][0]:
                raise ValueError(f"Invalid archive member: {name}")
            path = staging / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with source.extractfile(member) as data, path.open("xb") as out:
                shutil.copyfileobj(data, out)
            if not check(path, expected[name]):
                raise ValueError(f"Checksum failed for {name}")
            if not pending:
                return
    raise ValueError(f"Missing archive members: {sorted(pending)}")


def install(*, offline: bool = False, cache_dir: Path | None = None) -> None:
    expected = {**FILES, SAMPLE: SAMPLE_INFO}
    allowed = {prefix + name for _, _, prefix, names in ARCHIVES for name in names}
    if set(expected) != allowed | {VAD}:
        raise ValueError("ASR file manifest and installer do not match")
    missing = {name for name, info in expected.items() if not check(MODEL_DIR / name, info)}
    if not missing:
        print("X-ASR + SenseVoiceSmall + Silero VAD and test clip verified.")
        return
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=MODEL_DIR) as tmp:
        staging = Path(tmp)

        def acquire(name: str, sha: str) -> Path:
            path = staging / name
            if cache_dir is not None and (cache_dir / name).is_file():
                shutil.copyfile(cache_dir / name, path)
            elif offline:
                raise FileNotFoundError(f"Missing offline asset: {name}")
            else:
                print(f"Downloading {name} ...", flush=True)
                with urllib.request.urlopen(BASE + name, timeout=90) as response, path.open("xb") as out:
                    shutil.copyfileobj(response, out)
            if not verified(path, sha):
                raise ValueError(f"Checksum failed for {name}")
            return path

        for root, digest, prefix, names in ARCHIVES:
            members = {f"{root}/{name}": prefix + name for name in names if prefix + name in missing}
            if members:
                extract(acquire(root + ".tar.bz2", digest), members, staging, expected)
        if VAD in missing:
            acquire(VAD, FILES[VAD][1])

        # All required downloads and hashes have passed before replacing any file.
        for name in sorted(missing):
            target = MODEL_DIR / name
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.parent.resolve().is_relative_to(MODEL_DIR.resolve()):
                raise ValueError(f"Unexpected model directory: {name}")
            (staging / name).replace(target)
    print("X-ASR + SenseVoiceSmall + Silero VAD and test clip verified.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", help="Never make network requests")
    parser.add_argument("--cache-dir", type=Path, help="Directory containing official archives and VAD")
    args = parser.parse_args()
    install(offline=args.offline, cache_dir=args.cache_dir)
