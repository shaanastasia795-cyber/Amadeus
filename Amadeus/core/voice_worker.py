"""Child entry point. Only the GPT-SoVITS interpreter imports PyTorch."""


import json
import os
from pathlib import Path
import secrets
import sys


def choose_device(torch, force_cpu: bool) -> str:
    if force_cpu or not getattr(torch.version, "cuda", None) or not torch.cuda.is_available():
        return "cpu"
    # A driver can enumerate a GPU even when its architecture is unsupported
    # by this particular wheel. Run a real half-precision kernel before loading.
    trial = torch.ones((16, 16), dtype=torch.float16, device="cuda")
    if (trial @ trial)[0, 0].item() != 16:
        raise RuntimeError("CUDA FP16 self-test failed")
    return "cuda"


def offline(event, args):
    # All dictionaries and weights must be local, including imports that would
    # otherwise try to auto-install language resources at first use.
    if event == "socket.connect" and isinstance(args[1], tuple):
        if args[1][0] not in {"127.0.0.1", "::1"}:
            raise OSError("Offline voice worker")
    if event == "socket.getaddrinfo" and args[0] not in (None, "localhost", "127.0.0.1", "::1"):
        raise OSError("Offline voice worker")


class Synthesizer:
    """Keep one acoustic decoder on the device and switch only the semantic model."""
    def __init__(self, engine, profiles):
        self.engine = engine
        self.profiles = profiles
        self.current = "base"
        self.weights = {"base": Path(engine.configs.t2s_weights_path)}
        self.refs = set()

    def switch(self, name):
        if self.current == name:
            return
        if name not in self.weights:
            row = self.profiles.manifest()["gpt"][name]
            self.weights[name] = self.profiles.checked(self.profiles.ASSETS / row["path"], row["sha256"])
        # The upstream loader writes its config before the actual load can fail.
        self.current = None
        self.engine.init_t2s_weights(self.weights[name].as_posix())
        self.engine.prompt_cache["ref_audio_path"] = None
        self.engine.prompt_cache["prompt_text"] = None
        self.current = name

    def render(self, text, style):
        import io
        import wave
        import numpy as np

        p = self.profiles
        model, args = p.parameters(text, style)
        if style not in self.refs:
            try:
                p.checked(Path(args["ref_audio_path"]), p.manifest()["profiles"][style]["ref_sha256"])
                self.refs.add(style)
            except (OSError, ValueError):
                if style == p.DEFAULT:
                    raise
                return self.render(text, p.DEFAULT)
        try:
            self.switch(model)
        except Exception:
            # Restore an actual base model even after a partially completed switch.
            if model == "base":
                raise
            model = "base"
            self.current = None
            self.switch(model)
        # Exhaust the generator. GPT-SoVITS may yield silence before raising an error.
        [(rate, audio)] = list(self.engine.run(args))
        if (rate != 48000 or audio.ndim != 1 or audio.dtype != np.int16 or
                audio.size < rate // 10 or not np.any(audio)):
            raise ValueError("Invalid v5dev output")
        result = io.BytesIO()
        with wave.open(result, "wb") as wav:
            wav.setparams((1, 2, rate, 0, "NONE", "not compressed"))
            wav.writeframes(audio.astype("<i2", copy=False).tobytes())
        return result.getvalue(), style, model


def main():
    import asyncio
    key = os.environ.pop("AMADEUS_VOICE_SECRET")
    sys.addaudithook(offline)
    config_file = Path(sys.argv[sys.argv.index("-c") + 1])
    port = int(sys.argv[sys.argv.index("-p") + 1])
    cfg = json.loads(config_file.read_text(encoding="utf-8"))
    sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path.cwd())]
    from core import voice_profiles as profiles
    index = profiles.manifest()
    profiles.checked(Path(cfg["custom"]["t2s_weights_path"]), index["gpt"]["base"]["sha256"])
    profiles.checked(Path(cfg["custom"]["vits_weights_path"]), index["sovits"]["sha256"])
    from tools.portable_runtime import activate
    activate(change_cwd=True)
    import torch
    from fastapi import FastAPI, Request, Response
    import uvicorn
    from GPT_SoVITS.TTS_infer_pack.TTS import TTS, TTS_Config

    device = choose_device(torch, cfg["custom"]["device"] == "cpu")
    cfg["custom"].update(device=device, is_half=device == "cuda")
    config_file.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    print(f"RE:BOOT backend: {device}, torch {torch.__version__}", file=sys.stderr, flush=True)
    engine = TTS(TTS_Config(str(config_file)))
    phones, _, _ = engine.text_preprocessor.get_phones_and_bert("日本語の確認です。", "ja", "v5dev")
    if not phones:
        raise RuntimeError("Japanese text frontend returned no phonemes")
    synth = Synthesizer(engine, profiles)
    lock = asyncio.Lock()
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def private_api(request, call_next):
        if not secrets.compare_digest(request.headers.get("x-amadeus-voice", ""), key):
            return Response(status_code=403)
        return await call_next(request)

    @app.get("/ready")
    async def ready():
        return Response(device, media_type="text/plain")

    @app.post("/tts")
    async def tts(request: Request):
        payload = await request.json()
        if not isinstance(payload, dict) or set(payload) != {"text", "style"}:
            return Response(status_code=400)
        text, style = payload["text"], payload["style"]
        if (not isinstance(style, str) or style not in index["profiles"] or
                not isinstance(text, str) or not text.strip() or len(text) > 360):
            return Response(status_code=400)
        # One pipeline operation at a time even when the desktop abandons a request.
        async with lock:
            if await request.is_disconnected():
                return Response(status_code=499)
            try:
                wav, style, name = await asyncio.to_thread(synth.render, text, style)
            except Exception as error:
                print("Speech failed:", type(error).__name__, file=sys.stderr, flush=True)
                return Response(status_code=500)
            return Response(wav, media_type="audio/wav", headers={
                "X-Voice-Style": style, "X-Voice-GPT": name, "Cache-Control": "no-store"})


    uvicorn.run(app, host="127.0.0.1", port=port, workers=1, access_log=False, proxy_headers=False)


if __name__ == "__main__":
    main()
