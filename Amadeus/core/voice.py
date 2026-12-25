"""Private on-demand bridge to the installed GPT-SoVITS runtime."""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import time

import httpx

from core.voice_profiles import ASSETS, DEFAULT, manifest
from core.voice_style import choose_style

ROOT = Path(__file__).resolve().parents[1]
WORKER = ROOT / "core/voice_worker.py"
LEGACY_HOME = Path("D:/GPT-SoVITS/GPT-SoVITS-v2pro-20261006")


def _runtime_ready(home: Path) -> bool:
    try:
        return all((home / name).is_file() for name in (
            "runtime/python.exe", "tools/portable_runtime.py",
            manifest()["sovits"]["runtime_path"],
            "GPT_SoVITS/pretrained_models/gsv-v5-pretrained/vocoder.pth",
        ))
    except (OSError, ValueError, KeyError):
        return False


def _runtime_home() -> Path | None:
    # An explicit override also isolates tests and intentionally disabled installations.
    if override := os.environ.get("AMADEUS_GSV_HOME"):
        return Path(override)
    exe = os.environ.get("AMADEUS_EXE_DIR")
    candidates = [Path(exe) / "GPT-SoVITS"] if exe else []
    candidates.extend((ROOT.parent / "GPT-SoVITS", LEGACY_HOME))
    return next((home for home in candidates if _runtime_ready(home)), None)


class VoiceError(Exception):
    pass


class Voice:
    def __init__(self, data: Path):
        self.home = _runtime_home()
        self.data = data
        self.proc = None
        self.ready = False
        self.lock = asyncio.Lock()
        self.render = asyncio.Lock()
        self.last_use = 0
        self.url = ""
        self.secret = ""

    def installed(self):
        if self.home is None:
            self.home = _runtime_home()
        if self.home is None or not _runtime_ready(self.home):
            return False
        try:
            cfg = manifest()
            return all(p.is_file() for p in (
                WORKER, ASSETS / cfg["gpt"]["base"]["path"],
                ASSETS / cfg["profiles"][DEFAULT]["ref_audio_path"]))
        except (OSError, ValueError, KeyError):
            return False

    def state(self):
        if self.proc and self.proc.poll() is None:
            return "ready" if self.ready else "starting"
        return "off" if self.installed() else "missing"

    def _launch(self):
        if not self.installed():
            raise VoiceError("找不到 v5dev 运行环境或参考音，请检查 AMADEUS_GSV_HOME。")
        self.data.mkdir(parents=True, exist_ok=True)
        # TTS_Config writes back its YAML. Never let it touch the user's default profile.
        cfg = self.data / "kurisu-reboot.yaml"
        profile = manifest()
        values = dict(version="v5dev", device="cuda", is_half=True,
                      t2s_weights_path=(ASSETS / profile["gpt"]["base"]["path"]).as_posix(),
                      vits_weights_path=(self.home / profile["sovits"]["runtime_path"]).as_posix(),
                      bert_base_path="GPT_SoVITS/pretrained_models/chinese-roberta-wwm-ext-large",
                      cnhuhbert_base_path="GPT_SoVITS/pretrained_models/chinese-hubert-base")
        cfg.write_text(json.dumps({"custom": values}, ensure_ascii=False), encoding="utf-8")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        runtime = self.home / "runtime"
        env = os.environ.copy()
        for name in ("AMADEUS_API_KEY", "AMADEUS_API_BASE", "AMADEUS_MODEL"):
            env.pop(name, None)
        self.secret = secrets.token_hex(32)
        env.update(AMADEUS_VOICE_SECRET=self.secret, OMP_NUM_THREADS="2",
                   PATH=os.pathsep.join([str(runtime), str(runtime / "Lib/site-packages/torch/lib"),
                                         env.get("PATH", "")]),
                   HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
        self.ready = False
        # Only save startup diagnostics. The upstream process prints spoken text.
        self.proc = subprocess.Popen(
            [str(runtime / "python.exe"), "-I", "-B", "-u", "-X", "utf8", str(WORKER),
             "-a", "127.0.0.1", "-p", str(port), "-c", str(cfg)],
            cwd=self.home, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        import threading
        threading.Thread(target=self._drain, args=(self.proc,), daemon=True).start()

    def _drain(self, proc):
        with proc.stderr:
            startup = bytearray()
            for line in proc.stderr:
                if not self.ready and proc is self.proc:
                    startup += line
                    if len(startup) > 48000:
                        del startup[:-48000]
            if proc is self.proc and not self.ready:
                (self.data / "voice-startup.log").write_bytes(startup)

    async def start(self):
        async with self.lock:
            self.last_use = time.time()
            if self.state() == "ready":
                return
            if self.state() != "starting":
                self._launch()
            async with httpx.AsyncClient(trust_env=False, timeout=1.5) as client:
                deadline = time.monotonic() + 120
                while time.monotonic() < deadline:
                    if self.proc.poll() is not None:
                        raise VoiceError("v5dev 启动失败。请检查 data/voice-startup.log 和显存。")
                    with contextlib.suppress(httpx.HTTPError):
                        response = await client.get(self.url + "/ready", headers={"x-amadeus-voice": self.secret})
                        if response.is_success and response.text in {"cuda", "cpu"}:
                            self.ready = True
                            self.last_use = time.time()
                            return
                    await asyncio.sleep(.45)
            self.stop()
            raise VoiceError("v5dev 加载超时，请检查显存并重试。")

    async def speak(self, text: str, emotion: str, disconnected=None, *, style=None):
        async with self.render:
            if disconnected and await disconnected():
                return b""
            await self.start()
            if disconnected and await disconnected():
                return b""
            payload = dict(text=text, style=style if style is not None else choose_style(text, emotion))
            try:
                async with httpx.AsyncClient(trust_env=False, timeout=60) as client:
                    r = await client.post(self.url + "/tts", json=payload,
                                          headers={"x-amadeus-voice": self.secret})
                    if not r.is_success or not r.content.startswith(b"RIFF"):
                        raise VoiceError("v5dev 没有返回有效的语音，本条回复仅显示字幕。")
                    if style is not None and r.headers.get("X-Voice-Style") != style:
                        raise VoiceError("参考音不可用，本条回复仅显示字幕。")
                    return r.content
            except httpx.HTTPError as e:
                raise VoiceError("日语语音服务超时或中断，本条回复仅显示字幕。") from e
            finally:
                self.last_use = time.time()

    def expire(self):
        if self.proc and not self.lock.locked() and not self.render.locked() and time.time() - self.last_use > 600:
            self.stop()

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.proc.wait(timeout=3)
        self.proc = None
        self.ready = False
