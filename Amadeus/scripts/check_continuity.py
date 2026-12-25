"""Exercise V1.0 in a real browser with an isolated database and a local model fixture."""
import json
import time
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from check_proactive import ROOT, local_app

OUT = ROOT / "qa/v100"


def check(page, url, store, prompts):
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    # A long first session, a short conversation from three days ago, then
    # another current session. The desktop profile is never opened.
    with store.db() as db:
        for number in range(230):
            store.log("user", f"第 {number+1} 份草稿", db=db)
    store.new_session()
    old = time.time() - 3*86400
    store.log("user", "我把星图上最亮的几颗星都标好了。", origin="keyboard", now=old)
    store.log("assistant", "下一步就看看天鹅座的形状吧。", "次ははくちょう座を見ましょう。", now=old+3)
    store.new_session()
    store.log("user", "今天去看了潮汐。", origin="keyboard")
    for i in range(53):
        store.memory.add(f"标本编号 {i+1:03d}")

    page.goto(url, wait_until="networkidle")
    page.wait_for_selector("body.ready #stage.has-lab")
    page.click("[data-page=settings]")
    for key, value in (("reply_length","short"), ("banter","more"), ("questions","less")):
        with page.expect_response("**/api/preferences") as saved:
            page.locator(f'#style input[name={key}][value={value}]').check()
        assert saved.value.json()["prefs"][key] == value
        expect(page.locator("#styleStatus")).to_contain_text("已保存")
    page.locator("#settings").evaluate("e=>e.scrollTop=0")
    page.screenshot(path=OUT/"preferences.png")
    expect(page.locator("#continuity")).not_to_be_checked()
    with page.expect_response("**/api/preferences") as saved:
        page.check("#continuity")
    assert saved.value.json()["prefs"]["continuity"]
    page.reload(wait_until="networkidle")
    page.wait_for_selector("body.ready")
    page.click("[data-page=settings]")
    expect(page.locator("#continuity")).to_be_checked()
    expect(page.locator('#style [name=reply_length]:checked')).to_have_value("short")
    page.set_viewport_size({"width":360,"height":800})
    assert page.locator("#settings").evaluate("e=>e.scrollWidth===e.clientWidth")
    page.screenshot(path=OUT/"preferences-mobile.png")
    page.click("[data-page=memory]")
    expect(page.locator("#records button")).to_have_count(50)
    page.click("#nextPage")
    expect(page.locator("#records button")).to_have_count(3)
    page.fill("#search", "标本编号 053")
    expect(page.locator("#records button")).to_have_count(1)
    expect(page.locator("#paging")).to_be_hidden()
    page.click("[data-page=chat]")
    page.click("#history")
    page.locator("#archive .record").filter(has_text="星图").click()
    expect(page.locator("#resume")).to_be_visible()
    expect(page.locator("#composer")).to_be_hidden()
    assert page.locator(".chatline").evaluate("e=>e.scrollWidth===e.clientWidth")
    page.set_viewport_size({"width":1280,"height":800})
    page.screenshot(path=OUT/"resume.png")
    page.click("#resume")
    expect(page.locator("#composer")).to_be_visible()
    assert not prompts
    page.fill("#draft", "接着聊，上次说到哪里了？")
    page.click("#send")
    expect(page.locator("#thread .assistant .replay")).to_have_count(2, timeout=20000)
    assert len(prompts) == 1
    system = prompts[0][0]["content"]
    assert all(term in system for term in ("一两句","多一点打趣","少追问"))
    assert "天鹅座" in str(prompts[0][1:]) and "潮汐" not in str(prompts[0])
    assert "天鹅座" not in system
    page.reload(wait_until="networkidle")
    expect(page.locator("#thread .user")).to_have_count(2)
    page.click("#history")
    page.locator("#archive .record").filter(has_text="第 1 份").click()
    expect(page.locator("#thread .entry")).to_have_count(100)
    page.click("#older")
    expect(page.locator("#thread .entry")).to_have_count(200)
    page.click("#older")
    expect(page.locator("#thread .entry")).to_have_count(230)
    expect(page.locator("#older")).to_be_hidden()
    page.click("#resume")
    expect(page.locator("#thread .entry")).to_have_count(100)
    # Use local-only commands to exercise repeated appends and live DOM pruning.
    page.evaluate("""() => {
      const draft = document.querySelector('#draft');
      for(let i=0;i<56;i++){
        draft.value='暂停主动联系';
        document.querySelector('#composer').requestSubmit();
      }
    }""")
    final_id = 230+3+2+56*2
    page.wait_for_selector(f'[data-message-id="{final_id}"]', timeout=30000)
    rendered = page.locator("#thread .entry").count()
    assert 100 <= rendered <= 200, rendered
    page.click("#older")
    expect(page.locator("#thread .entry")).to_have_count(rendered+100)
    ids = page.locator("#thread .entry").evaluate_all("rows=>rows.map(r=>+r.dataset.messageId)")
    assert len(ids) == rendered+100 and ids == sorted(set(ids))
    assert len(prompts) == 1 and not errors, errors
    report = dict(model="local fixture", outboundRequests=0, stylePreserved=True, resumeAfterDays=3,
                  crossSessionLeak=False, memoryPages=[50,3], oldMessages=230,
                  liveAppends=112, renderedAfterTrimming=rendered, pageErrors=errors)
    (OUT/"continuity.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    print(json.dumps(report))


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True, parents=True)
    with local_app() as (url, clock, model), sync_playwright() as pw:
        import server
        prompts = []

        async def answer(messages, *, streaming):
            prompts.append(messages)
            yield "EMOTION: curious\nZH: 上次说到天鹅座了。\nJA: はくちょう座の話だったわね。"

        with patch.object(server.brain, "_completion", answer):
            browser = pw.chromium.launch(channel="chrome", headless=True, args=["--mute-audio","--enable-gpu"])
            try:
                page = browser.new_page(viewport={"width":1280,"height":800})
                check(page, url, server.studio, prompts)
                page.goto("about:blank")
            finally:
                browser.close()
