"""Run a browser smoke test against an isolated Lab. No model API or microphone."""
from pathlib import Path
from playwright.sync_api import sync_playwright
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT=Path(__file__).resolve().parents[1]


def check(url):
    problems=[]
    requests=[]
    sockets=[]
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome',headless=True,args=['--enable-gpu','--mute-audio'])
        p=browser.new_page(viewport=dict(width=1320,height=825))
        p.on('pageerror',lambda exc:problems.append(str(exc)))
        p.on('console',lambda c:problems.append(c.text) if c.type=='error' else None)
        p.on('response',lambda r:problems.append(str(r.status)+' '+r.url) if r.status>=400 else None)
        p.on('request',lambda r:requests.append(r.url))
        p.on('websocket',lambda ws:sockets.append(ws))
        p.goto(url,wait_until='networkidle')
        p.wait_for_selector('#stage.has-lab')
        p.wait_for_selector('body.ready')
        p.wait_for_selector('#loading',state='hidden')
        p.evaluate("window.firstCanvas=document.querySelector('#avatar')")
        def select(menu, name):
            p.locator('.lab-'+menu).click()
            p.locator('.lab-options button').filter(has_text=name).click()
        # Switch camera during playback of the existing local sample.
        p.locator('#sample').click()
        p.wait_for_selector('#captions')
        p.locator('.lab-switch').click()
        p.wait_for_selector('#stage.walking')
        p.locator('.lab-info').filter(has_text='Esc 释放鼠标').wait_for(state='attached')
        assert p.evaluate('document.pointerLockElement===firstCanvas')
        p.keyboard.press('Escape')
        assert p.evaluate('document.pointerLockElement===null')
        assert p.locator('#captions').is_visible()
        p.locator('#stop').click()
        p.wait_for_timeout(1400)
        p.locator('#draft').press_sequentially('wasd0123')
        assert p.input_value('#draft')=='wasd0123'
        p.locator('#draft').fill('')
        # The same model and socket must survive all mode, pose and camera changes.
        p.locator('#avatar').focus()
        p.keyboard.down('a')
        p.wait_for_timeout(350)
        p.keyboard.up('a')
        p.mouse.click(410,310)
        p.locator('.lab-info').filter(has_text='Esc 释放鼠标').wait_for(state='attached')
        p.mouse.move(570,330,steps=8)
        p.mouse.wheel(0,120)
        p.keyboard.press('Escape')
        select('pose','整理领带')
        for name in ['窗边','沙发','厨房','实验台']:
            select('home',name)
            p.wait_for_timeout(740)
        for name in ['午后','夕照','深夜','跟随时间']:
            select('light',name)
            p.wait_for_timeout(410)
        select('pose','扶额叹气')
        p.locator('.lab-switch').click()
        p.wait_for_timeout(1500)
        assert p.locator('.lab-switch').inner_text()=='进入 Lab'
        assert p.evaluate("window.firstCanvas===document.querySelector('#avatar')")
        assert p.evaluate("firstCanvas.getContext('webgl2').getError()===0")
        assert len(sockets)==1 and not sockets[0].is_closed()
        assert sum('Standing.moc3' in u for u in requests)==1
        for glb in ['architecture.glb','details.glb']:
            assert sum(glb in u for u in requests)==1
        p.set_viewport_size(dict(width=390,height=844))
        p.wait_for_timeout(400)
        assert p.locator('#avatar').bounding_box()['width']==390
        p.locator('#expand').click()
        p.wait_for_timeout(400)
        assert p.locator('#avatar').bounding_box()['height']==844
        p.locator('.lab-switch').click()
        p.keyboard.press('0')
        p.wait_for_timeout(1200)
        assert not problems, problems
        print('PASS: same socket, MOC3 and canvas during mode changes, local sample, input, movement, poses, views, lighting, portrait, WebGL.')
        browser.close()


def main():
    with tempfile.TemporaryDirectory() as temp:
        with socket.socket() as s:
            s.bind(('127.0.0.1',0))
            port=s.getsockname()[1]
        env=dict(os.environ,AMADEUS_DATA=temp,AMADEUS_API_FILE=str(Path(temp)/'api.json'),
                 AMADEUS_API_BASE='',AMADEUS_MODEL='',AMADEUS_API_KEY='',AMADEUS_GSV_HOME=temp)
        proc=subprocess.Popen([sys.executable,'run.py','--no-browser','--port',str(port)],cwd=ROOT,env=env)
        try:
            url=f'http://127.0.0.1:{port}/'
            opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
            for i in range(100):
                try:
                    with opener.open(url+'api/health',timeout=1):
                        break
                except OSError:
                    time.sleep(.1)
            check(url)
        finally:
            proc.terminate()
            proc.wait()


if __name__=='__main__':
    main()
