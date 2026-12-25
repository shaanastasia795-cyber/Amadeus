"""Browser check. Only the model transport is replaced. No external requests."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from unicodedata import normalize
from unittest.mock import patch

import httpx
from playwright.sync_api import expect, sync_playwright
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "qa/v100"
sys.path.insert(0, str(ROOT))


# Each opening needs *both* an independently stored preference and a detail
# from a real turn. Each user line on its own is deliberately insufficient.
SCENES = [
    ("我喜欢胶片摄影", "黄昏时分，白灯塔被海雾吞掉了一半。",
     "要是用胶片拍那座灯塔，我倒想等它快消失的时候再按快门，你呢？",
     "あの灯台をフィルムで撮るなら、私なら消えかけるまで待ってシャッターを切るけど、そっちは？"),
    ("我喜欢拍黑白照片", "我更想拍水里那道摇晃的倒影。",
     "明明是一直在晃的倒影，拍成黑白照片，反倒比岸上还安静，你不觉得奇怪吗？",
     "ずっと揺れてる水面の像が、白黒で撮ると岸辺より静かに見えるって、不思議じゃない？"),
    ("我喜欢自己冲洗照片", "暗房门口那面墙还空着。",
     "把同一张底片洗两次，挂到那面空墙上，看看曝光差半秒能把气氛改多少，怎么样？",
     "同じネガから露光を半秒ずらして二枚焼いて、あの壁に並べて雰囲気がどれだけ変わるか比べてみない？"),
]


def includes(data, text):
    # The application's context sanitizer normalizes full-width punctuation.
    return normalize("NFKC", text) in normalize("NFKC", json.dumps(data, ensure_ascii=False))


class Model:
    def __init__(self):
        self.openings = []

    async def completion(self, messages, *, streaming):
        assert streaming
        system = messages[0]["content"]
        payload = json.loads(messages[-1]["content"])
        if "来电者本轮发言" in payload:
            yield "EMOTION: neutral\nZH: 嗯，我在听。\nJA: うん、聞いてるよ。"
            return
        self.openings.append((system, payload))
        for note, turn, zh, ja in reversed(SCENES):
            if includes(payload.get("参考记录"), note) and includes(payload.get("近期对话"), turn):
                yield f"EMOTION: curious\nZH: {zh}\n"
                yield f"JA: {ja}"
                return
        yield "EMOTION: neutral\nZH: 缺少上下文。\nJA: 文脈が足りない。"


@contextmanager
def local_app():
    with tempfile.TemporaryDirectory() as home, patch.dict(
        os.environ, AMADEUS_DATA=home, AMADEUS_API_FILE=str(Path(home) / "empty.json"),
        AMADEUS_API_BASE="http://127.0.0.1:9", AMADEUS_MODEL="fixture", AMADEUS_API_KEY="", AMADEUS_GSV_HOME=home,
    ):
        import server
        from core import studio
        assert server.studio.path.parent == Path(home) and server.brain.configured()
        model = Model()
        # Keep the scheduler and incoming user messages on the same clock
        # past cooldown. Real browser and event-loop timers run normally.
        clock = SimpleNamespace(time=time.time, monotonic=time.monotonic)
        with (patch.object(server, "time", clock), patch.object(studio, "time", clock),
              patch.object(server.brain, "_completion", model.completion),
              patch.object(httpx.AsyncHTTPTransport, "handle_async_request",
                           side_effect=AssertionError("unexpected outbound HTTP request")),
              socket.socket() as sock):
            sock.bind(("127.0.0.1", 0))
            host = uvicorn.Server(uvicorn.Config(server.app, log_level="error", access_log=False))
            thread = threading.Thread(target=host.run, kwargs={"sockets": [sock]}, daemon=True)
            thread.start()
            try:
                for _ in range(120):
                    if host.started:
                        break
                    time.sleep(.1)
                assert host.started, "Local app failed to start"
                yield "http://127.0.0.1:" + str(sock.getsockname()[1]), clock, model
            finally:
                host.should_exit = True
                thread.join(timeout=10)


def check_width(page):
    overflow = page.evaluate("""() => [...document.querySelectorAll(
        'html,main,aside,nav,.page,.chatline,#behavior,#scroll,#composer,.entry'
    )].filter(el => el.clientWidth && (el.scrollWidth > el.clientWidth + 1 ||
        el.getBoundingClientRect().right > innerWidth + 1)).map(el => el.id || el.className || el.tagName)""")
    assert not overflow, overflow


def check(page, url, clock, model):
    errors, ticks = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def sent(frame):
        if isinstance(frame, str):
            packet = json.loads(frame)
            if packet.get("op") == "tick":
                ticks.append(packet)

    page.on("websocket", lambda ws: ws.on("framesent", sent))
    page.set_default_timeout(24000)
    page.goto(url, wait_until="networkidle")
    page.bring_to_front()
    page.wait_for_selector("body.ready #draft")
    expect(page.locator("#offline")).to_be_hidden()
    page.wait_for_selector("#loading", state="hidden")
    assert page.evaluate("document.hasFocus() && !document.hidden")

    settings = page.locator("#behavior")
    enabled = settings.locator("[name=proactive]")
    snooze = page.locator("#snooze")
    automatic = page.locator("article.entry.assistant.proactive")
    invited = page.locator("article.entry.assistant.invited")
    values = dict(idle=10, cooldown=1, quiet_from=0, quiet_to=0, daily_limit=2)

    def save(on):
        enabled.set_checked(on)
        with page.expect_response(url + "/api/preferences") as saved:
            settings.locator(".accent").click()
        assert saved.value.ok
        prefs = saved.value.json()["prefs"]
        expected = dict(values, proactive=on, topic_mode="mixed")
        assert all(prefs[key] == value for key, value in expected.items()), prefs
        if on:
            assert prefs["background"]

    def pause(on):
        with page.expect_response(url + "/api/proactive/snooze") as result:
            snooze.click()
        assert result.value.ok
        until = result.value.json()["initiative"]["paused_until"]
        if on:
            assert 3500 < until - time.time() < 3700
        else:
            assert not until

    def conversation(index):
        note, turn, *_ = SCENES[index]
        saved = page.request.post(url + "/api/memories", headers={"X-Amadeus": "1"},
                                  data={"content": note, "kind": "preference", "importance": 5})
        assert saved.ok, saved.text()
        page.fill("#draft", turn)
        page.press("#draft", "Enter")
        page.locator(".assistant.chat .replay").nth(index).wait_for()
        page.wait_for_selector("#startTopic:enabled")
        expect(page.locator("#thread .user")).to_have_count(index + 1)

    def verify_opening(index, article):
        article.locator(".replay").wait_for()
        assert len(model.openings) == index + 1
        system, payload = model.openings[index]
        note, turn, zh, ja = SCENES[index]
        assert "牧濑红莉栖" in system and "主动开场" in system
        assert not includes(system, note) and not includes(system, turn)
        assert includes(payload["参考记录"], note), payload
        assert includes(payload["近期对话"], turn), payload
        if index:
            assert includes(payload["近期已用开场"], SCENES[index - 1][2]), payload
        expect(article.locator(".msg")).to_have_text(zh)
        expect(article.locator("[lang=ja]")).to_have_text(ja)

    page.click("[data-page=plan]")
    expect(enabled).not_to_be_checked()
    expect(settings.locator("[name=background]")).not_to_be_checked()
    enabled.check()
    settings.locator("[name=background]").check()
    settings.locator("[name=topic_mode]").select_option("mixed")
    for key, value in values.items():
        settings.locator(f"[name={key}]").fill(str(value))
    save(True)
    page.wait_for_selector("#toast", state="hidden")
    page.locator("#plan").evaluate("node => node.scrollTop = 0")
    check_width(page)
    page.screenshot(path=OUT / "initiative.png")
    pause(True)
    page.reload(wait_until="networkidle")
    page.wait_for_selector("body.ready #draft")
    page.click("[data-page=plan]")
    expect(enabled).to_be_checked()
    expect(settings.locator("[name=background]")).to_be_checked()
    expect(settings.locator("[name=topic_mode]")).to_have_value("mixed")
    expect(snooze).to_have_text("恢复联系")
    for key, value in values.items():
        expect(settings.locator(f"[name={key}]")).to_have_value(str(value))
    pause(False)
    expect(snooze).to_have_text("暂停 1 小时")

    page.click("[data-page=chat]")
    conversation(0)
    draft = "还没写完，先留在这里"
    page.fill("#draft", draft)
    ticks.clear()
    page.wait_for_timeout(13500)
    assert len(ticks) >= 4 and all(tick["busy"] for tick in ticks), ticks
    expect(page.locator("#draft")).to_have_value(draft)
    expect(page.locator("#thread article")).to_have_count(2)
    assert not model.openings
    page.fill("#draft", "")
    verify_opening(0, automatic)
    expect(page.locator("#thread .user")).to_have_count(1)
    expect(page.locator("#sub")).to_have_text(automatic.locator(".msg").inner_text())
    page.wait_for_timeout(800)  # Let the expression settle for the screenshot.
    page.screenshot(path=OUT / "proactive.png")

    # A reload resets UI state and idle timers. After another idle interval,
    # the durable unanswered message must still suppress a second opening.
    page.reload(wait_until="networkidle")
    automatic.locator(".replay").wait_for()
    clock.time = lambda: time.time() + 65
    ticks.clear()
    page.wait_for_timeout(14500)
    assert any(t["idle"] >= values["idle"] and not t["busy"] for t in ticks), ticks
    expect(automatic).to_have_count(1)
    assert len(model.openings) == 1
    assert page.request.get(url + "/api/state").json()["initiative"]["waiting"]

    # Playwright normally makes every page report focus, even an inactive tab.
    # Let Chrome track real tab focus and verify the unread indicator clears.
    conversation(1)
    session = page.context.new_cdp_session(page)
    session.send("Emulation.setFocusEmulationEnabled", {"enabled": False})
    title = page.title()
    other = page.context.new_page()
    other.bring_to_front()
    page.wait_for_function("!document.hasFocus()")
    verify_opening(1, automatic.nth(1))
    expect(page).to_have_title("有新消息 · Amadeus")
    assert any(t.get("background") for t in ticks)
    assert page.is_hidden("#stop")
    page.bring_to_front()
    page.wait_for_function("title => document.hasFocus() && document.title === title", arg=title)
    other.close()
    session.detach()

    conversation(2)
    clock.time = lambda: time.time() + 130
    ticks.clear()
    page.wait_for_timeout(14500)
    assert any(t["idle"] >= values["idle"] and not t["busy"] for t in ticks), ticks
    quota = page.request.get(url + "/api/state").json()["initiative"]
    assert quota["today"] == 2 and not quota["waiting"], quota
    assert len(model.openings) == 2

    page.set_viewport_size({"width": 360, "height": 844})
    page.click("[data-page=plan]")
    settings.wait_for()
    expect(enabled).to_be_checked()
    page.wait_for_timeout(250)  # Finish the restored switch transitions.
    page.locator("#plan").evaluate("node => node.scrollTop = 0")
    check_width(page)
    page.screenshot(path=OUT / "initiative-mobile.png")
    save(False)
    page.click("[data-page=chat]")
    page.click("#startTopic")
    verify_opening(2, invited)
    expect(page.locator("#thread .user")).to_have_count(3)
    expect(automatic).to_have_count(2)
    check_width(page)
    page.wait_for_selector("#toast", state="hidden")
    page.screenshot(path=OUT / "invited-mobile.png")
    assert not errors, errors
    report = dict(mockModel=True, externalRequests=0, preferencesSaved=True, pauseAndResume=True,
                  openingsWithPersonaMemoryAndHistory=len(model.openings), recentOpeningsProvided=True,
                  draftProtected=True, foreground=1, unansweredAfterReload=1,
                  background=1, unreadTitleCleared=True, dailyLimitRespected=True,
                  invitedWithAutomationOff=1, openingReplays=page.locator(".proactive .replay,.invited .replay").count(),
                  layoutWidths=[1250, 360], pageErrors=errors)
    (OUT / "proactive.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report))


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    with local_app() as (url, clock, model), sync_playwright() as pw:
        override = os.environ.get("AMADEUS_TEST_CHROME")
        options = {"executable_path": override} if override else {"channel": "chrome"}
        browser = pw.chromium.launch(headless=True, args=["--mute-audio", "--enable-gpu"], **options)
        try:
            context = browser.new_context(viewport={"width": 1250, "height": 780})
            page = context.new_page()
            check(page, url, clock, model)
        finally:
            browser.close()
