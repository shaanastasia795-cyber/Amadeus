"""Assets shared by the app and its isolated GPT-SoVITS interpreter."""
from functools import lru_cache
from pathlib import Path
import hashlib
import json
import re
import secrets

ASSETS = Path(__file__).resolve().parents[2] / "Voice/SGRE_Steam_Kurisu/REBOOT_run/branches/recommended"
SAMPLE = ASSETS / "samples/平静理性.wav"
DEFAULT = "calm"


@lru_cache(maxsize=1)
def manifest():
    return json.loads((ASSETS / "profiles.json").read_text(encoding="utf-8"))


def checked(path, expected):
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            raise ValueError("Unexpected voice asset: " + path.name)
    return path


def parameters(text, style, *, seed=None):
    """Resolve trusted local assets. Never accept paths or a model name from a request."""
    cfg = manifest()
    profile = cfg["profiles"][style]
    gpt = profile["gpt"]
    guard = cfg["guards"].get(style)
    if guard and re.search(guard["pattern"], text):
        gpt = guard["fallback_gpt"]
    # The audition seed belongs to the bundled preview. Inference reseeds Python's RNG.
    if seed is None:
        seed = secrets.randbelow(2**31 - 1) + 1
    args = dict(cfg["settings"], text=text, prompt_text=profile["prompt_text"],
                ref_audio_path=str(ASSETS / profile["ref_audio_path"]), seed=seed)
    return gpt, args
