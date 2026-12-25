r"""Assemble and test the private Windows x64 runtime from Amadeus/.venv.

Run .venv\Scripts\python.exe -I -X utf8 desktop\runtime.py from Amadeus.
No installer, network access, activated environment or system PATH is needed.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from importlib.metadata import distributions
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


APP = Path(__file__).resolve().parents[1]
BUILD = APP / "desktop/build"
OUTPUT = BUILD / "payload/Amadeus/python"
SITE = APP / ".venv/Lib/site-packages"

# The desktop host calls FastAPI through ASGI without running an HTTP server.
PACKAGES = {
    "annotated-doc", "annotated-types", "anyio", "certifi", "fastapi", "h11",
    "httpcore", "httpx", "idna", "numpy", "opentelemetry-api", "pydantic",
    "pydantic-core", "sherpa-onnx", "sherpa-onnx-core", "starlette",
    "typing-extensions", "typing-inspection",
}
SKIP_STDLIB = {
    "__phello__", "__pycache__", "ensurepip", "idlelib", "lib2to3", "msilib",
    "site-packages", "ssl.py", "test", "tests", "tkinter", "turtle.py", "turtledemo", "venv",
}


def interpreter(dest: Path):
    cfg = (APP / ".venv/pyvenv.cfg").read_text(encoding="utf-8")
    fields = dict(line.split(" = ", 1) for line in cfg.splitlines() if " = " in line)
    if os.name != "nt" or not fields["version"].startswith("3.12."):
        raise RuntimeError("需要 Windows x64 版 CPython 3.12 虚拟环境。")
    base = Path(fields["home"])
    for name in ("python.exe", "python3.dll", "python312.dll", "vcruntime140.dll",
                 "vcruntime140_1.dll", "LICENSE.txt"):
        shutil.copyfile(base / name, dest / name)
    # Extension modules and their supporting libraries stay adjacent.
    for binary in (base / "DLLs").iterdir():
        if binary.suffix not in {".dll", ".pyd"}:
            continue
        if binary.name.startswith(("_test", "_ctypes_test", "_tkinter", "tcl", "tk86", "_msi")):
            continue
        shutil.copyfile(binary, dest / binary.name)
    lib = base / "Lib"
    # This project's CPython build opens an adjacent certificate distrust
    # list via __file__. Keep both files intact on the real filesystem.
    (dest / "Lib").mkdir()
    for src in (lib / "ssl.py", *lib.glob("*.pem")):
        shutil.copyfile(src, dest / "Lib" / src.name)
    with ZipFile(dest / "python312.zip", "w", ZIP_DEFLATED, compresslevel=6) as archive:
        for root, dirs, files in os.walk(lib):
            dirs[:] = sorted(set(dirs) - SKIP_STDLIB)
            for name in sorted(files):
                if name.endswith(".py") and name not in SKIP_STDLIB:
                    src = Path(root) / name
                    archive.write(src, src.relative_to(lib).as_posix())
    # Do not invoke site, read user .pth files, or consult PYTHONPATH. The
    # desktop engine adds its own application directory based on __file__.
    (dest / "python312._pth").write_text(
        "python312.zip\n.\nLib\nLib/site-packages\n", encoding="ascii")


def dependencies(dest: Path):
    installed = {d.name.lower().replace("_", "-"): d for d in distributions(path=[str(SITE)])}
    missing = PACKAGES - installed.keys()
    if missing:
        raise RuntimeError(f"项目虚拟环境缺少依赖 {sorted(missing)}")
    for name in sorted(PACKAGES):
        dist = installed[name]
        if not dist.files:
            raise RuntimeError(f"缺少文件清单 {name}")
        for entry in dist.files:
            rel = Path(entry)
            if rel.anchor or ".." in rel.parts or "__pycache__" in rel.parts:
                continue
            if rel.parts[0].endswith(".dist-info"):
                # Retain all package and vendored licenses, plus distribution
                # metadata needed by importlib.metadata and OpenTelemetry.
                if rel.name in ("RECORD", "INSTALLER", "direct_url.json", "REQUESTED"):
                    continue
            elif rel.name.lower().startswith(("license", "copying", "notice")):
                pass
            elif rel.suffix not in {".py", ".pyd", ".pem", ".dll"}:
                continue
            elif {"tests", "test", "f2py", "include", ".agents"} & set(rel.parts):
                continue
            elif rel.name.startswith("sherpa-onnx-c"):
                # Python binds directly to _sherpa_onnx.pyd and onnxruntime.dll.
                continue
            out = dest / "Lib/site-packages" / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(SITE / rel, out)


PROBE = r"""
import importlib.util, platform, sqlite3, ssl, sys, wave
from pathlib import Path
import certifi, fastapi, httpx, numpy, pydantic, sherpa_onnx

runtime = Path(sys.executable).parent.resolve()
assert platform.machine().lower() in ("amd64", "x86_64")
assert sys.version_info[:2] == (3, 12) and sys.maxsize > 2**32
assert sys.flags.isolated and sys.flags.no_site and sys.flags.utf8_mode
assert all(Path(p).resolve().is_relative_to(runtime) for p in sys.path), sys.path
assert all(importlib.util.find_spec(m) is None for m in ("pip", "uvicorn", "websockets", "playwright"))
tls = ssl.create_default_context(cafile=certifi.where())
assert tls.cert_store_stats()["x509_ca"] > 0
with httpx.Client(verify=tls, trust_env=False):
    pass
with sqlite3.connect("本地记忆.sqlite") as db:
    assert db.execute("select ?", ("实验室",)).fetchone() == ("实验室",)
db.close()
assert numpy.allclose(numpy.linalg.inv(numpy.eye(3)), numpy.eye(3))
assert numpy.isclose(numpy.fft.fft([1., 1.])[0], 2.)
sys.path.insert(0, str(runtime.parent))
from core import asr
mic = asr.Recognizer()
with wave.open(str(asr.MODEL_DIR / "test_wavs/0.wav"), "rb") as source:
    sample = source.readframes(source.getnframes()) + bytes(32000)
result = "".join(mic.feed(sample[i:i+1280])["final"] for i in range(0, len(sample), 1280)) + mic.finish()
assert "介绍" in result and "研究感兴趣" in result, result
print("CPython", platform.python_version(), "x64 / SQLite", sqlite3.sqlite_version, "/", ssl.OPENSSL_VERSION)
print("FastAPI", fastapi.__version__, "/ httpx", httpx.__version__, "/ NumPy", numpy.__version__,
      "/ sherpa-onnx", sherpa_onnx.__version__, "/ ONNX Runtime", sherpa_onnx.onnxruntime_version)
print("ASR:", result)
"""


def check(app: Path):
    """Try a relocated app with a Chinese path, separate storage and no dev PATH."""
    for sub in ("desktop", "core", "web", "models/asr/test_wavs"):
        (app / sub).mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(APP))
    try:
        from core.asr import FILES
    finally:
        sys.path.pop(0)
    for rel in ("server.py", "desktop/engine.py", "core/worldbook.md", "models/asr/test_wavs/0.wav",
                *("models/asr/" + name for name in FILES)):
        (app / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(APP / rel, app / rel)
    for src in (APP / "core").iterdir():
        if src.suffix in {".py", ".txt"}:
            shutil.copyfile(src, app / "core" / src.name)
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP",
                                      "PROCESSOR_ARCHITECTURE") if k in os.environ}
    env.update(PATH=str(Path(env["SYSTEMROOT"]) / "System32"), PYTHONPATH=str(SITE),
               PYTHONHOME=str(app / "不存在"), AMADEUS_DATA=str(app / "本地数据"))
    cmd = [str(app / "python/python.exe"), "-I", "-X", "utf8", "-u"]
    subprocess.run([*cmd, "-B", "-c", PROBE], env=env, cwd=app, check=True, timeout=90)
    engine = subprocess.run(
        [*cmd, "desktop/engine.py"], cwd=app, env=env, check=True, timeout=45,
        input='{"type":"shutdown"}\n', stdout=subprocess.PIPE, encoding="utf-8")
    if json.loads(engine.stdout.strip()).get("type") != "ready":
        raise RuntimeError("桌面引擎未正常启动。")
    print("Engine ready, clean shutdown.")


def build() -> Path:
    scratch = BUILD / "runtime"
    if scratch.resolve() != scratch or OUTPUT.resolve() != OUTPUT:
        raise RuntimeError("构建目录中包含重定向路径，请检查 desktop/build。")
    scratch.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="运行检查 ", dir=scratch) as tmp:
        work = Path(tmp)
        staged = work / "python"
        staged.mkdir()
        interpreter(staged)
        dependencies(staged)
        check(work)
        # Stage a clean copy, excluding caches created by the exact engine command.
        clean = work / "verified"
        shutil.copytree(staged, clean, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        if OUTPUT.exists():
            if any(OUTPUT.iterdir()) and not (OUTPUT / "python312._pth").is_file():
                raise RuntimeError("目标不是已生成的私有运行时，已停止覆盖。")
            OUTPUT.rename(work / "previous")
        try:
            clean.rename(OUTPUT)
        except OSError:
            if (work / "previous").exists():
                (work / "previous").rename(OUTPUT)
            raise
    size = sum(p.stat().st_size for p in OUTPUT.rglob("*") if p.is_file())
    print(f"{OUTPUT} ({size / 2**20:.1f} MiB)")
    return OUTPUT


if __name__ == "__main__":
    build()
