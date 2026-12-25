"""Build the WebView2 UI in the payload, leaving the shared web client intact."""

import shutil
from pathlib import Path


HERE = Path(__file__).resolve().parent
WEB = HERE.parent / "web"
TARGET = HERE / "build" / "payload" / "Amadeus" / "web"


def replace_html(source: str, old: str, new: str) -> str:
    if source.count(old) != 1:
        raise RuntimeError(f"桌面适配未匹配到唯一的 HTML 片段，请检查 index.html。片段为 {old[:70]!r}")
    return source.replace(old, new)


def html_source(source: str) -> str:
    source = source.replace("提醒会在本页显示，离线期间错过的会在下次连接时补发。",
                            "提醒会在应用内显示，关闭期间错过的提醒会在下次启动时补发。")
    source = source.replace("只在页面可见", "只在窗口可见")
    source = replace_html(source, "配置仅保存到本机 api.json，密钥为明文。保存时不会发送请求。",
                          '接口配置保存在本机 <span style="overflow-wrap:anywhere">%LOCALAPPDATA%/Amadeus/api.json</span>。'
                          '密钥以明文保存。保存时不会发送请求。')
    # Match the web server's local-only resource policy for the virtual host.
    return replace_html(source, '<meta charset="utf-8">', """<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self' blob:; worker-src 'self' blob:; object-src 'none'; base-uri 'none'; form-action 'none'">""")


def prepare() -> None:
    html = html_source((WEB / "index.html").read_text(encoding="utf-8-sig"))
    shutil.copytree(WEB, TARGET, dirs_exist_ok=True)
    shutil.copy2(HERE / "bridge.js", TARGET / "bridge.js")
    (TARGET / "index.html").write_text(html, encoding="utf-8", newline="\n")
    preview = WEB / "lab" / "index.html"
    if preview.is_file():
        page = preview.read_text(encoding="utf-8-sig").replace('href="/"', 'href="/web/index.html"')
        (TARGET / "lab" / "index.html").write_text(page, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    prepare()
