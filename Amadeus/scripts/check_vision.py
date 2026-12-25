"""Exercise the real browser, ASR and chat transport with only local test fixtures."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core import asr, vision

OUT = ROOT / "qa/v100"


class Provider(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        assert self.path == "/v1/chat/completions"
        req = json.loads(self.rfile.read(int(self.headers["content-length"])))
        messages = req["messages"]
        system, last = messages[0]["content"], messages[-1]["content"]
        assert vision.PREFIX not in str(messages[:-1])
        photo = isinstance(last, list)
        if photo:
            assert len(last) == 2 and last[0]["type"] == "text" and last[1]["type"] == "image_url"
            assert vision.valid_frame(last[1]["image_url"]["url"])
        self.server.calls.append((system, photo))
        if self.server.reject and photo:
            self.send_error(400, "image input not supported")
            return
        if "本轮为主动开场" in system:
            reply = "ZH: 你对记忆实验感兴趣吗？\nJA: 記憶の実験に興味はある？"
        elif photo:
            reply = "ZH: 收到这张照片了。\nJA: 写真、届いたわ。"
        elif "厨房机位" in system:
            reply = "ZH: 你现在朝着厨房，炉子上放着铝壶。\nJA: 今は台所のほうね。コンロの上にやかんがあるわ。"
        else:
            reply = "ZH: 我在研究所。\nJA: ラボにいるわ。"
        body = json.dumps({"choices": [{"message": {"content": reply}, "finish_reason": "stop"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@contextmanager
def local_app():
    with tempfile.TemporaryDirectory() as home, ThreadingHTTPServer(("127.0.0.1", 0), Provider) as mock:
        mock.calls, mock.reject = [], False
        threading.Thread(target=mock.serve_forever, daemon=True).start()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        url = f"http://127.0.0.1:{port}/"
        env = dict(os.environ, AMADEUS_DATA=home, AMADEUS_API_FILE=str(Path(home) / "empty.json"),
                   AMADEUS_API_BASE=f"http://127.0.0.1:{mock.server_port}", AMADEUS_MODEL="模拟视觉模型",
                   AMADEUS_API_KEY="", AMADEUS_GSV_HOME=home)
        app = subprocess.Popen([sys.executable, "-X", "utf8", "run.py", "--no-browser", "--port", str(port)],
                               cwd=ROOT, env=env)
        try:
            direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            for _ in range(100):
                try:
                    with direct.open(url + "api/health", timeout=1):
                        break
                except OSError:
                    time.sleep(.1)
            else:
                raise TimeoutError("local application failed to start")
            yield url, mock
        finally:
            app.terminate()
            app.wait(10)
            mock.shutdown()


def check(page, url, model):
    errors, image_ops = [], []
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    def sent(data):
        if isinstance(data, str) and vision.PREFIX in data:
            image_ops.append(json.loads(data)["op"])

    page.on("websocket", lambda ws: ws.on("framesent", sent))
    page.goto(url + "?light=amber", wait_until="networkidle")
    page.wait_for_selector("body.ready #stage.has-lab")
    page.bring_to_front()
    expect(page.locator("#camera")).to_have_attribute("aria-pressed", "false")

    def say(text):
        page.fill("#draft", text)
        page.click("#send")

    def answered(count):
        expect(page.locator("#thread .assistant")).to_have_count(count, timeout=20000)
        expect(page.locator("#stop")).to_be_hidden(timeout=12000)

    say("你在哪儿？")
    answered(1)
    assert "当前 Lab 光照为夕照" in model.calls[0][0] and "通话近景" in model.calls[0][0]
    page.click("#camera")
    expect(page.locator("#cameraConsent")).to_be_visible()
    page.screenshot(path=OUT / "consent.png")
    page.click("#cameraCancel")
    expect(page.locator("#cameraPreview")).to_be_hidden()
    # Hold the synthetic device permission long enough to try sending a draft.
    page.evaluate("""() => {
        const devices=navigator.mediaDevices, get=devices.getUserMedia.bind(devices);
        devices.getUserMedia=opts=>new Promise(resolve=>{
            window.grant=()=>{devices.getUserMedia=get;resolve(get(opts));};
        });
    }""")
    page.click("#camera")
    page.click("#cameraStart")
    say("你收到我这边的画面了吗？")
    expect(page.locator("#draft")).to_have_value("你收到我这边的画面了吗？")
    assert len(model.calls) == 1
    page.evaluate("grant()")
    page.wait_for_selector("#cameraPreview.live")
    assert page.evaluate("document.querySelector('#cameraVideo').srcObject.getAudioTracks().length") == 0
    page.click("#send")
    answered(2)
    expect(page.locator(".user .meta").last).to_contain_text("已附图")
    page.screenshot(path=OUT / "camera.png")
    page.click("#startTopic")
    answered(3)
    assert "本轮为主动开场" in model.calls[-1][0]
    page.click(".lab-switch")
    page.keyboard.press("Escape")
    page.click(".lab-home")
    page.get_by_role("button", name="厨房", exact=True).click()
    page.click(".lab-light")
    page.get_by_role("button", name="深夜", exact=True).click()
    page.wait_for_timeout(1300)
    page.click("#mic")
    answered(4)
    page.click("#mic")
    expect(page.locator(".user.mic .meta")).to_contain_text("已附图")
    assert "厨房机位" in model.calls[-1][0] and "当前 Lab 光照为深夜" in model.calls[-1][0]
    page.set_viewport_size({"width": 360, "height": 800})
    page.wait_for_timeout(450)
    page.locator("#scroll").evaluate("node=>node.scrollTop=node.scrollHeight")
    page.screenshot(path=OUT / "mobile.png")
    page.click("#cameraClose")
    page.set_viewport_size({"width": 1280, "height": 800})
    say("现在 Lab 镜头朝哪儿？")
    answered(5)
    assert "厨房机位" in model.calls[-1][0] and "炉灶" in model.calls[-1][0]
    assert [photo for _, photo in model.calls] == [False, True, False, True, False]
    assert image_ops == ["say", "view"], image_ops
    assert vision.PREFIX not in page.request.get(url + "api/history").text()
    page.screenshot(path=OUT / "lab.png")

    model.reject = True
    page.click("#camera")
    page.click("#cameraStart")
    page.wait_for_selector("#cameraPreview.live")
    say("检查不支持图片的模型。")
    expect(page.locator("#thread .system").last).to_contain_text("支持图片输入")
    expect(page.locator("#cameraPreview")).to_be_hidden()
    assert page.evaluate("document.querySelector('#cameraVideo').srcObject === null")
    say("纯文字还可以吗？")
    answered(6)
    assert len(model.calls) == 7 and not model.calls[-1][1] and not errors, errors
    report = dict(fakeDevices=True, loopbackModel=True, draftPreserved=True, textPhoto=True, voicePhoto=True,
                  labWithoutCamera=True, openingWithoutPhoto=True, imageRejectionRecovery=True,
                  photosByRequest=[photo for _, photo in model.calls], pageErrors=errors)
    (OUT / "vision.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    print(json.dumps(report))


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    sample = asr.MODEL_DIR / "test_wavs/0.wav"
    assert sample.exists()
    with local_app() as (url, model), sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True, args=[
            "--mute-audio", "--enable-gpu", "--use-fake-ui-for-media-stream",
            "--use-fake-device-for-media-stream", f"--use-file-for-fake-audio-capture={sample}%noloop"])
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 800})
            check(page, url, model)
            page.goto("about:blank")
        finally:
            browser.close()
