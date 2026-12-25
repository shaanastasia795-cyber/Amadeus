"""Build a single Windows x64 desktop executable. Run with Amadeus/.venv Python."""
import argparse
from contextlib import contextmanager
import hashlib
from itertools import permutations
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from zipfile import ZipFile, ZIP_DEFLATED, ZIP_STORED, ZipInfo

HERE = Path(__file__).resolve().parent
APP = HERE.parent
PROJECT = APP.parent
TRANSITIONS = PROJECT / "Kurisu_R17_Kling/Transitions"
TRANSITION_FILES = {
    "manifest.json": TRANSITIONS / "Fast144/manifest.json",
    "rig.json": TRANSITIONS / "poses/rig.json",
    "hair.jpg": TRANSITIONS.parent / "Flow_4K/Flow_披发补画.jpg",
    **{f"clips/{a}{b}.mp4": TRANSITIONS / f"Fast144/clips/{a}{b}.mp4"
       for a, b in permutations("ABCDE", 2)},
}
VOICE = PROJECT / "Voice/SGRE_Steam_Kurisu/REBOOT_run/branches/recommended"
# panel.json: calm / line / base, seed 1729. Only this preview is shipped.
SAMPLE_HASH = "1923ee5c9c79453fd3b1f3bd7424566c427d0f8ebc490e8bdbce92fa54c69e4b"
BUILD = HERE / "build"
BUILD.mkdir(exist_ok=True)
PRIV = BUILD / "payload/Amadeus/python"
CSC = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
VERSION = "1.0.4402.50"
SDK = BUILD / "webview2.nupkg"
SDK_HASH = "ce932a5fc2e49a050839434eec3d31f8ff0b7cb8e2ffcc79cb541b256f4b1f2b"
FILES = ["lib/net462/Microsoft.Web.WebView2.Core.dll", "lib/net462/Microsoft.Web.WebView2.WinForms.dll",
         "build/native/x64/WebView2Loader.dll", "LICENSE.txt", "NOTICE.txt"]
sys.path.insert(0, str(HERE))
import prepare_ui
import embedding_assets
from core import asr


def digest(file):
    with file.open("rb") as src:
        return hashlib.file_digest(src,"sha256").hexdigest()


def sdk():
    if not SDK.is_file() or digest(SDK) != SDK_HASH:
        url = f"https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/{VERSION}/microsoft.web.webview2.{VERSION}.nupkg"
        with urllib.request.urlopen(url,timeout=70) as src, SDK.open("wb") as dest:
            shutil.copyfileobj(src,dest)
    if digest(SDK) != SDK_HASH:
        raise RuntimeError("WebView2 SDK 校验失败")
    with ZipFile(SDK) as sdk_zip:
        for entry in FILES:
            (BUILD / Path(entry).name).write_bytes(sdk_zip.read(entry))


def run(cmd):
    subprocess.run(cmd, cwd=HERE, check=True)


def voice_files():
    """Package just the selected GPTs and prompts. SoVITS lives in the external runtime."""
    manifest = VOICE / "profiles.json"
    cfg = json.loads(manifest.read_text(encoding="utf-8-sig"))
    weights, profiles = cfg["gpt"], cfg["profiles"]
    if set(weights) != {"base", "angry", "defend", "shy", "sad"} or len(profiles) != 10:
        raise ValueError("新版语音清单缺少权重或情绪配置")

    def checked(relative, folder, suffix, expected):
        path = (VOICE / relative).resolve(strict=True)
        if (path.parent != VOICE / folder or path.suffix != suffix
                or path.relative_to(VOICE).as_posix() != relative or digest(path) != expected):
            raise ValueError(f"语音资源路径或 SHA-256 校验失败: {relative}")
        return path

    assets = [manifest]
    for spec in weights.values():
        assets.append(checked(spec["path"], "weights", ".ckpt", spec["sha256"]))
    for spec in profiles.values():
        ref = checked(spec["ref_audio_path"], "references", ".wav", spec["ref_sha256"])
        text = ref.with_suffix(".txt")
        if (spec["gpt"] not in weights or text.resolve(strict=True) != text
                or text.read_text(encoding="utf-8-sig").strip() != spec["prompt_text"]):
            raise ValueError(f"参考音配置与台词不符: {ref.name}")
        assets.extend((ref, text))
    if len(assets) != len(set(assets)):
        raise ValueError("语音清单包含重复文件")
    sample = checked(profiles["calm"]["sample"], "samples", ".wav", SAMPLE_HASH)
    for path in [*assets, sample]:
        yield path, path.relative_to(PROJECT).as_posix()
    yield sample, "Display/assets/sample.wav"


@contextmanager
def python_payload(reuse):
    if not reuse:
        import runtime
        yield runtime.build()
        return
    try:
        # rglob silently skips directories it cannot enumerate on Windows.
        next(PRIV.iterdir(), None)
        with (PRIV / "python.exe").open("rb"):
            pass
    except FileNotFoundError:
        import runtime
        yield runtime.build()
    except PermissionError:
        # A previous build may be owned by a different account. Reuse only
        # its verified Python subtree, without changing the original payload.
        archive = BUILD / "resources.zip"
        package = (BUILD / "Package.cs").read_text(encoding="ascii")
        if f'const string Hash="{digest(archive)}";' not in package:
            raise RuntimeError("上一次构建的资源包校验失败，无法复用 Python。")
        with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
            with ZipFile(archive) as previous:
                for name in previous.namelist():
                    # embedding_assets supplies its own verified msvcp140.dll.
                    if name.startswith("Amadeus/python/") and name != "Amadeus/python/msvcp140.dll":
                        previous.extract(name, tmp)
            print("Reusing Python from verified resources.zip")
            yield Path(tmp) / "Amadeus/python"
    else:
        yield PRIV


def content(python=PRIV):
    # Explicit allowlist. Never bundle a local user's settings, keys, memory or logs.
    yield from embedding_assets.files()
    for entry in FILES:
        filename = Path(entry).name
        yield BUILD / filename, "WebView2/" + filename
    yield APP / "server.py", "Amadeus/server.py"
    yield HERE / "engine.py", "Amadeus/desktop/engine.py"
    yield APP / "core/worldbook.md", "Amadeus/core/worldbook.md"
    for source in (APP / "core").iterdir():
        if source.suffix in (".py", ".txt"):
            yield source, "Amadeus/core/" + source.name
    for name, (size, sha) in asr.FILES.items():
        src = APP / "models/asr" / name
        if src.stat().st_size != size or not asr.verified(src, sha):
            raise ValueError(f"语音识别模型校验失败: {name}")
        yield src, "Amadeus/models/asr/" + name
    for name in ("X-ASR.txt", "SenseVoiceSmall.md", "NOTICE.md"):
        yield HERE / "asr-licenses" / name, "Amadeus/models/asr/licenses/" + name
    yield from voice_files()
    yield PROJECT / "交付/preview/live2dcubismcore.min.js", "Display/assets/preview/live2dcubismcore.min.js"
    yield APP / "web/lab/assets/poster.png", "Display/assets/lab.png"
    for relative, path in TRANSITION_FILES.items():
        yield path, "Display/assets/transitions/" + relative
    for folder, prefix in [(PROJECT / "Kurisu_R16_1/Model/Standing","Display/assets/standing/"),
                           (python,"Amadeus/python/")]:
        for src in folder.rglob("*"):
            if src.is_file() and "__pycache__" not in src.parts:
                yield src, prefix + src.relative_to(folder).as_posix()
    for src in (APP / "web").rglob("*"):
        if not src.is_file():
            continue
        relative = src.relative_to(APP / "web").as_posix()
        if relative in {"lab/index.html","lab/preview.js","lab/assets/poster.png","bridge.js"}:
            continue
        if src.suffix.lower() not in {".js",".json",".txt",".html",".css",".jpg",".jpeg",".png",".svg",".glb",".webp",".wasm",".woff2"}:
            continue
        yield prepare_ui.TARGET / relative, "Display/web/" + relative
    yield HERE / "bridge.js", "Display/web/bridge.js"


def pack(python=PRIV):
    target = BUILD / "resources.tmp"
    with ZipFile(target, "w", ZIP_DEFLATED, compresslevel=2) as out:
        # The shared FastAPI module validates its mount at import. The real UI
        # is deliberately in a different folder, outside all engine files.
        out.writestr(ZipInfo("Amadeus/web/.keep"), b"")
        for path, name in sorted(content(python), key=lambda pair: pair[1]):
            meta = ZipInfo(name)
            if path.suffix.lower() == '.mp4':
                meta.compress_type = ZIP_STORED
            elif path.suffix.lower() not in ('.jpg','.png','.zip','.ckpt','.pth','.gguf'):
                meta.compress_type = ZIP_DEFLATED
                meta._compresslevel = 2
            with path.open('rb') as source, out.open(meta,'w') as dest:
                shutil.copyfileobj(source, dest, 1<<20)
        expected = ["Amadeus/python/python.exe", "Amadeus/python/python312.zip",
                    "Amadeus/python/Lib/site-packages/fastapi/__init__.py",
                    "Amadeus/desktop/engine.py", "Display/web/index.html",
                    "Amadeus/models/embedding/" + embedding_assets.WEIGHTS,
                    "Amadeus/core/voice_worker.py", "Display/assets/sample.wav",
                    "Amadeus/core/persona.txt", "Amadeus/core/worldbook.md", "Amadeus/core/worldbook.py",
                    "Amadeus/core/performance.py", "Amadeus/core/affect.py", "Amadeus/core/topics.py",
                    "Amadeus/core/studio.py", "Display/web/avatar.js",
                    "Amadeus/core/vision.py", "Amadeus/core/lab.py", "Display/web/camera.js",
                    "Display/web/app.js", "Display/web/audio.js", "Display/web/transport.js", "Display/web/transitions.js",
                    "Amadeus/models/embedding/llama.dll", "Display/web/bridge.js","Display/web/lab/scene.js",
                    "Display/web/lab/assets/details.glb","Display/assets/standing/Standing.moc3"]
        expected.extend("Amadeus/models/asr/" + relative for relative in asr.FILES)
        expected.extend("Display/assets/transitions/" + relative for relative in TRANSITION_FILES)
        if not set(expected).issubset(out.namelist()):
            raise RuntimeError("打包缺少必需资源")
        print(f"Bundled {len(out.namelist())} files, {target.stat().st_size/2**20:.1f} MiB")
    sha = digest(target)
    target.replace(BUILD / "resources.zip")
    (BUILD / "Package.cs").write_text(
        'static class Package { public const string Id="'+sha[:14]+'"; public const string Hash="'+sha+'"; }',
        encoding="ascii")


def compile_app():
    run([CSC, "/nologo", "/platform:x64", "/out:build\\Icon.exe", "/r:System.Drawing.dll", "Icon.cs"])
    run([BUILD / "Icon.exe", "build\\Amadeus.ico"])
    run([CSC, "/nologo", "/platform:x64", "/t:winexe", "/codepage:65001", "/optimize+",
         "/r:build\\Microsoft.Web.WebView2.Core.dll", "/r:build\\Microsoft.Web.WebView2.WinForms.dll",
         "/r:System.IO.Compression.dll", "/win32icon:build\\Amadeus.ico", "/win32manifest:app.manifest",
         "/resource:build\\resources.zip,Amadeus.package", "/out:build\\Amadeus.exe",
         "build\\Package.cs", "Program.cs", "DesktopWindow.cs", "DesktopChecks.cs"])
    print("Compiled",BUILD / "Amadeus.exe")


if __name__ == "__main__":
    options = argparse.ArgumentParser()
    options.add_argument("--reuse-python", action="store_true")
    options.add_argument("--shell-only", action="store_true")
    options.add_argument("--publish", action="store_true",help="Place the executable in the project root.")
    args = options.parse_args()
    sdk()
    if not args.shell_only:
        with python_payload(args.reuse_python) as python:
            prepare_ui.prepare()
            pack(python)
    compile_app()
    if args.publish:
        out = PROJECT / "Amadeus.exe"
        stage = BUILD / "publish.tmp"
        shutil.copyfile(BUILD / "Amadeus.exe",stage)
        stage.replace(out)
        print("Published",out,digest(out))
