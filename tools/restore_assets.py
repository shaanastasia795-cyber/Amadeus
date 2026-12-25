"""从获准使用的 Amadeus v1.0.1 桌面包恢复本地开发资源。

使用 Python 3.12。脚本采用 GPL-3.0-only。恢复的素材适用各自的许可，详见 ASSETS.md。
本工具不运行 EXE，不联网，也不安装 Cubism Core 或 GPT-SoVITS。
"""

import argparse
import hashlib
from itertools import permutations
import os
from pathlib import Path, PureWindowsPath
import shutil
import stat
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile


ROOT = Path(__file__).resolve().parents[1]
EXE_SHA256 = "e29443834a370e4265d72c1683c6bc806a01609e8f3a5b73a8618b36d8ea90f5"
PACKAGE_ENTRIES = 888


def assets():
    """内嵌文件名与源码所需路径。所有目标都由此表指定。"""
    voice = "Voice/SGRE_Steam_Kurisu/REBOOT_run/branches/recommended"
    references = """
        reSG02_07_KRS0001 reSG02_07_KRS0073 reSG02_13_KRS0014 reSG02_14_KRS0015 reSG03_02_KRS0008
        reSG04_13_KRS0032 reSG05_04_KRS0053 reSG10_04_KRS0040 reSG10_04_KRS0057 reSG11_08_KRS0005
    """.split()
    for name in [
        "profiles.json", "samples/平静理性.wav",
        *(f"weights/REBOOT_{model}.ckpt" for model in "GPT-e3 angry defend shy sad".split()),
        *(f"references/{ref}.{ext}" for ref in references for ext in ("wav", "txt")),
    ]:
        yield f"{voice}/{name}", f"{voice}/{name}"

    expressions = """
        Angry Blush Closed Doubt PortraitAngry PortraitBlush PortraitDoubt PortraitNeutral
        PortraitSmile PortraitStartle Smile Speaking StarEyes Startle Sweat Tears Wink
    """.split()
    motions = """
        AdjustTie ArmStudy Body Close CloseIdle CloseToPoint Conversation Fold FoldToHip
        FoldToSigh FoldToTie HipHold HipIn HipOut HipToFold HipToSigh Hold Idle IdleToSigh
        IdleToTie Land Open Point PointIdle PointToClose Portrait Showcase Sigh SighHold
        SighToFold SighToHip SighToIdle SighToTie StepStudy TieHold TieIn TieOut TieStudy
        TieToFold TieToIdle TieToSigh ToeTap Unfold
    """.split()
    for name in [
        "Standing.cdi3.json", "Standing.moc3", "Standing.model3.json", "Standing.physics3.json",
        "sounds/Kurisu_demo.wav",
        *(f"textures/texture_{i:02d}.png" for i in range(5)),
        *(f"expressions/{expr}.exp3.json" for expr in expressions),
        *(f"motions/{motion}.motion3.json" for motion in motions),
    ]:
        yield f"Display/assets/standing/{name}", f"Kurisu_R16_1/Model/Standing/{name}"

    transitions = "Display/assets/transitions"
    project = "Kurisu_R17_Kling"
    yield f"{transitions}/hair.jpg", f"{project}/Flow_4K/Flow_披发补画.jpg"
    yield f"{transitions}/rig.json", f"{project}/Transitions/poses/rig.json"
    for name in ["manifest.json", *(f"clips/{a}{b}.mp4" for a, b in permutations("ABCDE", 2))]:
        yield f"{transitions}/{name}", f"{project}/Transitions/Fast144/{name}"

    lab = "web/lab/assets"
    yield "Display/assets/lab.png", f"Amadeus/{lab}/poster.png"
    for name in "architecture.glb details.glb amber.jpg day.jpg night.jpg sky-amber.jpg sky-day.jpg".split():
        yield f"Display/{lab}/{name}", f"Amadeus/{lab}/{name}"

    # 与 Amadeus/core/asr.py 的运行时清单一致。许可随源码保存在 desktop/asr-licenses。
    for name in (
        "silero_vad.onnx",
        "x-asr/encoder.int8.onnx", "x-asr/decoder.onnx", "x-asr/joiner.int8.onnx", "x-asr/tokens.txt",
        "sensevoice/model.int8.onnx", "sensevoice/tokens.txt",
    ):
        path = f"Amadeus/models/asr/{name}"
        yield path, path
    for name in """
        Qwen3-Embedding-0.6B-Q8_0.gguf model-card.md Qwen-LICENSE llama.cpp-LICENSE
        LICENSE-LLVM-OpenMP llama.dll libomp.dll ggml.dll ggml-base.dll
        ggml-cpu-alderlake.dll ggml-cpu-cannonlake.dll ggml-cpu-cascadelake.dll
        ggml-cpu-cooperlake.dll ggml-cpu-haswell.dll ggml-cpu-icelake.dll ggml-cpu-ivybridge.dll
        ggml-cpu-piledriver.dll ggml-cpu-sandybridge.dll ggml-cpu-sapphirerapids.dll
        ggml-cpu-skylakex.dll ggml-cpu-sse42.dll ggml-cpu-x64.dll ggml-cpu-zen4.dll
    """.split():
        path = f"Amadeus/models/embedding/{name}"
        yield path, path


def validate_name(name):
    if ("\x00" in name or "\\" in name or ":" in name or any(
        not part or part.endswith((".", " ")) or PureWindowsPath(part).is_reserved()
        for part in name.split("/")
    )):
        raise ValueError(f"不安全的相对路径 {name!r}")


def target(relative):
    validate_name(relative)
    path = ROOT
    parts = relative.split("/")
    for index, part in enumerate(parts):
        path /= part
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if (stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError(f"路径包含链接或重解析点，已停止 {path}")
        if index < len(parts) - 1 and not stat.S_ISDIR(info.st_mode):
            raise ValueError(f"上级目录已被文件占用 {path}")
    if path.resolve() != path:
        raise ValueError(f"目标路径发生重定向 {path}")
    return path


def plan(package):
    entries = package.infolist()
    if len(entries) != PACKAGE_ENTRIES or len({item.filename.casefold() for item in entries}) != len(entries):
        raise ValueError("内嵌资源数量不符或文件名重复")
    for item in entries:
        validate_name(item.filename)
        if item.orig_filename != item.filename or stat.S_ISLNK(item.external_attr >> 16):
            raise ValueError("内嵌文件名异常或包含链接")
    if package.testzip() is not None:
        raise ValueError("内嵌资源 CRC 校验失败")

    pending = []
    for member, relative in assets():
        item = package.getinfo(member)
        path = target(relative)
        if not path.exists():
            pending.append((item, relative))
            continue
        if path.is_file() and path.stat().st_size == item.file_size:
            with path.open("rb") as local, package.open(item) as source:
                local_hash = hashlib.file_digest(local, "sha256").digest()
                if local_hash == hashlib.file_digest(source, "sha256").digest():
                    continue
        raise ValueError(f"目标已存在且内容不同，请先自行备份并移开 {path}")
    return pending


def install(package, pending, required):
    if shutil.disk_usage(ROOT).free < required:
        raise OSError("仓库所在磁盘空间不足")
    # 先写入同一卷上的临时目录。硬链接发布完整文件，若目标刚被创建则失败，绝不覆盖。
    with TemporaryDirectory(dir=ROOT, prefix=".amadeus-assets-") as staging:
        staged = []
        for index, (item, relative) in enumerate(pending):
            temp = Path(staging) / str(index)
            with package.open(item) as src, temp.open("xb") as dest:
                shutil.copyfileobj(src, dest, length=1024 * 1024)
            if temp.stat().st_size != item.file_size:
                raise ValueError(f"文件长度不符 {relative}")
            staged.append((temp, relative))

        created = []
        try:
            for temp, relative in staged:
                target(relative).parent.mkdir(parents=True, exist_ok=True)
                os.link(temp, target(relative))
                created.append((temp, relative))
        except BaseException:
            for temp, relative in reversed(created):
                try:
                    path = target(relative)
                    if path.samefile(temp):
                        path.unlink()
                except (OSError, ValueError):
                    print(f"无法回退，请检查 {relative}")
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path, help="Amadeus-v1.0.1-win-x64.exe 路径")
    parser.add_argument("--check", action="store_true", help="只校验 EXE、资源与目标路径，不写文件")
    args = parser.parse_args()
    try:
        with args.exe.open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != EXE_SHA256:
                raise ValueError("EXE 的 SHA-256 不匹配，请使用指定的 v1.0.1 版本")
            source.seek(0)
            with ZipFile(source) as package:
                pending = plan(package)
                size = sum(item.file_size for item, _ in pending)
                total = len(list(assets()))
                print(f"校验通过。共 {total} 个资源，已有 {total - len(pending)} 个相同文件，"
                      f"待恢复 {len(pending)} 个（{size:,} 字节）。")
                if not args.check and pending:
                    install(package, pending, size)
                    print(f"恢复完成，项目根目录为 {ROOT}")
    except (OSError, ValueError, KeyError, BadZipFile) as exc:
        parser.exit(1, f"恢复检查或写入失败：{exc}\n")


if __name__ == "__main__":
    main()
