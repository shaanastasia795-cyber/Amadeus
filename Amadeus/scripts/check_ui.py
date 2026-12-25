"""Browser smoke test. Local fixtures only. No user DB, API or microphone."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from threading import Thread
import time
import urllib.request

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
WAV = ROOT.parent / 'Voice/SGRE_Steam_Kurisu/REBOOT_run/branches/recommended/samples/平静理性.wav'
SAMPLE_ZH = '先把两份记录按顺序比较一下吧。'
SAMPLE_JA = 'まずは、二つの記録を順番に比べてみましょう。'
ASR = ROOT / 'models/asr/test_wavs/0.wav'
requests = []


class Provider(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        assert self.path == '/v1/chat/completions'
        payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        assert payload['stream'] and payload['model'] == 'browser-fixture'
        requests.append(payload)
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()
        try:
            for chunk in ('EMOTION: neutral\nZH: '+SAMPLE_ZH[:6], SAMPLE_ZH[6:]+'\nJA: '+SAMPLE_JA[:4],
                          SAMPLE_JA[4:]):
                raw = json.dumps({'choices':[{'delta':{'content':chunk}}]}, ensure_ascii=False)
                self.wfile.write(('data: ' + raw + '\n\n').encode())
                self.wfile.flush()
                time.sleep(.24)
            self.wfile.write(b'data: [DONE]\n\n')
        except OSError:  # interrupted turn
            pass


def screenshot(page, name):
    if '--screenshots' in sys.argv:
        (ROOT / 'qa').mkdir(exist_ok=True)
        page.screenshot(path=ROOT / 'qa' / f'{name}.png')


def check(url, mock):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True, args=[
            '--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream',
            '--use-file-for-fake-audio-capture='+str(ASR)+'%noloop'])
        p = browser.new_page(viewport={'width':1440,'height':900})
        p.set_default_timeout(14000)
        errors = []
        played = []
        p.on('pageerror', lambda e: errors.append(str(e)))
        p.on('dialog', lambda d: d.accept())
        # Exercise the actual player with the matching RE:BOOT clip, without
        # starting inference or generating new speech during automated testing.
        p.route('**/api/voice/start',lambda r:r.fulfill(json={'voice':'ready'}))
        def reuse(r):
            played.append(r.request.post_data_json)
            r.fulfill(path=WAV,content_type='audio/wav')
        p.route('**/api/voice', reuse)
        p.goto(url,wait_until='networkidle')
        p.wait_for_selector('#loading',state='hidden')
        p.wait_for_selector('#offline')
        p.locator('#sample time').filter(has_text='0:03').wait_for()
        assert 'RE:BOOT' in p.locator('#intro .sampletitle').text_content()
        screenshot(p,'desktop')
        p.set_viewport_size({'width':390,'height':844})
        p.wait_for_timeout(320)
        screenshot(p,'mobile')
        p.click('#sample')
        p.wait_for_selector('#captions')
        assert p.locator('#sub').text_content() == SAMPLE_ZH
        assert p.locator('#jp').text_content() == SAMPLE_JA
        p.click('#stop')
        p.wait_for_selector('#captions',state='hidden')
        p.set_viewport_size({'width':1280,'height':800})

        def say(text):
            p.fill('#draft',text)
            p.press('#draft','Enter')
            p.locator('.user').filter(has_text=text).last.wait_for()

        say('我叫小澄，我喜欢红茶。')
        say('我最近在准备考试，压力有点大。')
        p.click('[data-page=memory]')
        p.locator('#records button').filter(has_text='我叫小澄').click()
        p.fill('#edit [name=content]', '我叫小林')
        p.click('#edit .accent')
        p.locator('#records button').filter(has_text='我叫小林').wait_for()
        screenshot(p,'memory')
        p.click('[data-page=chat]')
        p.click('#new')
        p.wait_for_selector('#intro')
        say('你还记得我叫什么吗？')
        p.locator('#thread .info').filter(has_text='我叫小林').wait_for()
        say('三秒后提醒我休息')
        p.wait_for_selector('#thread .reminder')
        p.click('#mic')
        p.locator('#thread .user').filter(has_text='研究感兴趣').wait_for()
        p.click('#mic')
        p.click('#configure')
        p.fill('#api [name=base]',mock+'/v1')
        p.fill('#api [name=model]','browser-fixture')
        assert p.input_value('#api [name=base]') == mock+'/v1'
        assert p.input_value('#api [name=model]') == 'browser-fixture'
        p.click('#saveApi')
        try:
            p.wait_for_selector('#draft',timeout=3000)
            assert p.is_hidden('#offline')
        except Exception:
            print('Settings',p.locator('body').inner_text(),errors)
            raise
        assert not requests
        p.click('#sound')
        say('这两份记录该怎么核对？')
        p.wait_for_selector('.assistant')
        p.locator('#link').filter(has_text='正在说话').wait_for()
        assert len(played)==1 and played[0]['text']==SAMPLE_JA
        assert '我叫小林' in str(requests[-1]) and '我叫小澄' not in str(requests[-1])
        screenshot(p,'call-check')
        p.keyboard.press('Escape')
        p.wait_for_selector('#stop',state='hidden')
        say('等我说完。')
        p.locator('.assistant').nth(1).wait_for()
        p.click('#stop')
        p.wait_for_timeout(1100)
        assert p.locator('.assistant').count()==1 and len(played)==1
        p.reload(wait_until='networkidle')
        assert p.locator('.assistant').count()==1
        p.click('#history')
        p.locator('#archive button').filter(has_text='我叫小澄').click()
        p.wait_for_selector('#composer',state='hidden')
        p.click('#new')
        p.wait_for_selector('#composer')
        p.click('[data-page=settings]')
        p.click('#detach')
        p.click('[data-page=chat]')
        p.wait_for_selector('#offline')
        assert not errors, errors
        browser.close()
    print('UI OK: WebGL, mobile, sample playback, memory, reminder, ASR, API, WAV, interrupt, reload, archive.')


def main():
    with tempfile.TemporaryDirectory() as home, ThreadingHTTPServer(('127.0.0.1',0),Provider) as mock:
        Thread(target=mock.serve_forever,daemon=True).start()
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0))
            port = sock.getsockname()[1]
        env = dict(os.environ, AMADEUS_API_FILE=str(Path(home)/'isolated.json'), AMADEUS_DATA=home,
                   AMADEUS_API_BASE='', AMADEUS_MODEL='', AMADEUS_API_KEY='', AMADEUS_GSV_HOME=home)
        proc = subprocess.Popen([sys.executable,'run.py','--no-browser','--port',str(port)],cwd=ROOT,env=env)
        try:
            url = f'http://127.0.0.1:{port}/'
            for _ in range(100):
                try:
                    with urllib.request.urlopen(url+'api/health',timeout=.5):
                        break
                except OSError:
                    time.sleep(.1)
            check(url, f'http://127.0.0.1:{mock.server_port}')
        finally:
            proc.terminate()
            proc.wait()
            mock.shutdown()


if __name__ == '__main__':
    main()
