"""Run the local core and open the call page only after it is listening."""
import argparse
import contextlib
import json
import socket
import threading
import time
import urllib.request
import webbrowser


def online(url):
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                url + "api/health", timeout=1) as response:
            return json.load(response).get("app") == "amadeus-local"
    except (OSError, ValueError, AttributeError):
        return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=18790)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--lab", action="store_true", help="直接打开实验室漫游预览")
    opts = parser.parse_args()
    url = f"http://127.0.0.1:{opts.port}/"
    page = url + ("web/lab/index.html" if opts.lab else "")

    def launch():
        for i in range(60):
            if online(url):
                if not opts.no_browser:
                    webbrowser.open(page)
                return
            time.sleep(.2)

    if online(url):
        print("本地服务已在运行", page)
        launch()
        return
    with contextlib.closing(socket.socket()) as sock:
        try:
            sock.bind(("127.0.0.1", opts.port))
        except OSError:
            raise SystemExit(f"端口 {opts.port} 已占用，请用 run.py --port 指定其他端口。")
    import uvicorn
    print("Amadeus  " + page + "\n请保留窗口。按 Ctrl+C 退出服务并释放语音模型。", flush=True)
    threading.Thread(target=launch, daemon=True).start()
    uvicorn.run("server:app", host="127.0.0.1", port=opts.port, access_log=False,
                # Allow a single bounded JPEG (base64) plus the normal text envelope.
                ws_max_size=768 * 1024, log_level="warning")


if __name__ == "__main__":
    main()
