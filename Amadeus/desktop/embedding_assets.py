"""Install or verify the pinned Qwen3 GGUF and llama.cpp CPU assets.

Run this script to populate models/embedding. The offline desktop packaging
function files() only reads, verifies and enumerates existing assets.
"""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import shutil
import sys
import tempfile
from urllib.request import urlopen
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.embedding import HOME, SHA256, WEIGHTS, verify


REVISION = "370f27d7550e0def9b39c1f16d3fbaa13aa67728"
QWEN = "https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF"
RELEASE = "https://github.com/ggml-org/llama.cpp/releases/download/b13683/llama-b13683-bin-win-cpu-x64.zip"
ARCHIVE_SHA = "ccda6033fdd95d62093ff3239e4ffc5edaf4eb08691e7457c2bc840f85c8e545"
OPENMP_SHA = "fdad1758a9e1f9d5a81e18879b3406772115edc92c24bfa36b70c654f325e8e4"
MSVCP_SHA = "a4c2229bdc2a2a630acdc095b4d86008e5c3e3bc7773174354f3da4f5beb9cde"
DOWNLOADS = {
    WEIGHTS: (f"{QWEN}/resolve/{REVISION}/{WEIGHTS}?download=true", SHA256),
    "model-card.md": (f"{QWEN}/raw/{REVISION}/README.md",
                      "5dc596e802ce79342678281d42ec4b98fbee2fee241758df330cdc35cc15d29f"),
    "Qwen-LICENSE": ("https://www.apache.org/licenses/LICENSE-2.0.txt",
                     "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30"),
    "llama.cpp-LICENSE": ("https://raw.githubusercontent.com/ggml-org/llama.cpp/b13683/LICENSE",
                          "94f29bbed6a22c35b992c5c6ebf0e7c92f13b836b90f36f461c9cf2f0f1d010d"),
}


def _matches(path: Path, digest: str) -> bool:
    if not path.is_file():
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == digest


def _download(url: str, digest: str, dest: Path):
    print(f"Downloading {dest.name} ...", flush=True)
    with urlopen(url, timeout=180) as src, dest.open("wb") as dst:
        shutil.copyfileobj(src, dst, 1 << 20)
    if not _matches(dest, digest):
        raise ValueError(f"SHA-256 verification failed: {dest.name}")


def install():
    HOME.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=HOME) as temp:
        staging = Path(temp)
        for name, (url, digest) in DOWNLOADS.items():
            if not _matches(HOME / name, digest):
                _download(url, digest, staging / name)
                (staging / name).replace(HOME / name)
        try:
            verify(HOME)
            if _matches(HOME / "LICENSE-LLVM-OpenMP", OPENMP_SHA):
                return
        except RuntimeError:
            pass
        archive = staging / "llama.zip"
        _download(RELEASE, ARCHIVE_SHA, archive)
        with ZipFile(archive) as package:
            for name in package.namelist():
                if name not in {"llama.dll", "ggml.dll", "ggml-base.dll", "libomp.dll",
                                "LICENSE-LLVM-OpenMP"} and not (
                    name.startswith("ggml-cpu-") and name.endswith(".dll") and Path(name).name == name
                ):
                    continue
                temp_file = staging / name
                temp_file.write_bytes(package.read(name))
                temp_file.replace(HOME / name)
    verify(HOME)


def files():
    """Return only the verified model, runtime DLLs, model card and licenses."""
    verify(HOME)
    for name, (_, digest) in DOWNLOADS.items():
        if name != WEIGHTS and not _matches(HOME / name, digest):
            raise ValueError(f"Missing or invalid {name}")
    if not _matches(HOME / "LICENSE-LLVM-OpenMP", OPENMP_SHA):
        raise ValueError("Missing or invalid OpenMP license")
    # The NumPy 2.5.5 Windows x64 wheel supplies this VC++ runtime under a
    # hashed name. The llama.cpp import table looks it up by its original name.
    app = Path(__file__).resolve().parents[1]
    msvcp = app / ".venv/Lib/site-packages/numpy.libs" / f"msvcp140-{MSVCP_SHA[:32]}.dll"
    if not _matches(msvcp, MSVCP_SHA):
        raise ValueError("Missing MSVCP140 runtime from the pinned x64 NumPy wheel")
    yield msvcp, "Amadeus/python/msvcp140.dll"
    for path in [*(HOME / name for name in DOWNLOADS), HOME / "LICENSE-LLVM-OpenMP", *sorted(HOME.glob("*.dll"))]:
        yield path, "Amadeus/models/embedding/" + path.name


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true", help="Check existing files without network access")
    args = parser.parse_args()
    if not args.verify:
        install()
    content = list(files())
    print(f"Verified {len(content)} files, {sum(p.stat().st_size for p, _ in content):,} bytes.")
