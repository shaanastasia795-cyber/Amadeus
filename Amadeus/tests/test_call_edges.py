"""Lifecycle cases that span API requests, playback and idle ticks."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import time
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import httpx

from core import brain, voice
from core.studio import Studio, adjust, BASELINE
import test_integration


class EdgeTests(IsolatedAsyncioTestCase):
    def setUp(self):
        # Use the same isolated module fixture as the HTTP/WS tests.
        fixture = test_integration.IntegrationTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.app = fixture.app
        self.db = self.app.studio
        self.events = []
        self.ws = SimpleNamespace(send_json=AsyncMock(side_effect=self.events.append))
        self.call = self.app.Call(self.ws)

    async def test_forget_utterance_stays_local(self):
        with patch.dict('os.environ', AMADEUS_MODEL='fake', AMADEUS_API_BASE='https://test.invalid/v1'):
            self.db.memory.add('我叫青木')
            for text in ['请忘记青木，我叫松原。', '把青木忘掉吧']:
                with patch.object(brain,'reply') as provider:
                    await self.call.ask(text,'keyboard')
                    await asyncio.sleep(0)
                    provider.assert_not_called()
            self.assertEqual(self.db.history(prompt=True), [])
            self.assertEqual([item["content"] for item in self.db.memory.list()], ['我叫松原'])

    async def test_barge_in_waits_for_words_and_happens_only_once(self):
        self.call.rec_generation = self.db.generation
        frames = iter(["", "你", "你好", "你好啊"])
        self.call.rec = SimpleNamespace(feed=lambda _: {"partial": next(frames), "final": "", "speech": True})
        await self.call.pcm(bytes(1280))
        self.assertEqual([e["event"] for e in self.events], ["asr"])
        for _ in range(3):
            await self.call.pcm(bytes(1280))
        self.assertEqual(sum(e["event"] == "interrupted" for e in self.events), 1)
        self.assertFalse(self.db.history())

    async def test_manual_finish_drops_a_stale_utterance(self):
        self.call.rec_generation = self.db.generation
        def finish():
            self.db.erase()
            return "旧会话的语音"
        self.call.rec = SimpleNamespace(finish=finish)
        await self.call.receive({"op": "mic", "on": False})
        self.assertFalse(self.db.history())
        self.assertEqual([e["event"] for e in self.events], ["mic"])
        self.assertFalse(self.events[-1]["on"])

    async def test_pending_audio_cannot_undo_clear(self):
        self.call.rec_generation = self.db.generation

        def feed(_):
            self.db.erase()
            return {"partial":"", "final":"我叫青木", "speech":False}

        self.call.rec = SimpleNamespace(feed=feed)
        await self.call.pcm(bytes(1280))
        self.assertIsNone(self.call.rec)
        self.assertFalse(self.db.history())
        self.assertFalse(self.db.memory.list())
        self.assertEqual(self.events[-1]["event"], 'mic')

    async def test_two_tabs_only_one_initiates_and_optout_cancels(self):
        gate, entered = asyncio.Event(), asyncio.Event()
        async def reply(*_, **kwargs):
            entered.set()
            await gate.wait()
            yield {"zh":"你好。","ja":"こんにちは。","emotion":"happy"}
        self.db.memory.add("我在备考",kind="goal")
        self.db.put("prefs",dict(proactive=True,quiet_from=0,quiet_to=0))
        other = self.app.Call(self.ws)
        clock = SimpleNamespace(time=lambda:time.time()+600, monotonic=lambda:time.monotonic()+600)
        with patch.object(self.app,"time",clock), patch.object(brain,"configured",return_value=True), \
                patch.object(brain,"reply",side_effect=reply) as provider:
            await asyncio.gather(*[call.tick({"idle":600,"busy":False}) for call in (self.call, other)])
            await asyncio.wait_for(entered.wait(),2)
            self.db.put("prefs",dict(proactive=False))
            gate.set()
            await asyncio.gather(*(c.task for c in (self.call,other) if c.task))
            provider.assert_called_once()
            self.assertFalse(self.db.history())
            self.assertEqual(self.events[-1]['event'],'interrupted')

    async def test_affect_persists_but_cools(self):
        state = self.db.accept("你这个笨蛋","keyboard")["affect"]
        self.assertEqual(state["mood"],"annoyed")
        reopened = Studio(self.db.path)
        self.assertGreater(reopened.affect()["irritation"],.3)
        self.assertLess(reopened.affect(time.time()+5400)["irritation"],.01)
        self.assertGreater(reopened.affect()["familiarity"],BASELINE["familiarity"])
        self.assertEqual(adjust(state,time.time(),'对不起')['mood'],'happy')


class VoiceTransportTests(IsolatedAsyncioTestCase):
    async def test_existing_reference_and_response(self):
        # Use only the project's pre-existing sample as the HTTP response.
        from core.voice_profiles import SAMPLE
        wav = SAMPLE.read_bytes()
        v = voice.Voice(Path(tempfile.gettempdir()))
        v.start = AsyncMock()
        v.url='http://127.0.0.1:45678'
        def fake(request):
            self.assertEqual(str(request.url), v.url+'/tts')
            payload=json.loads(request.content)
            self.assertEqual(payload, {"text":"確認。", "style":"calm"})
            self.assertEqual(request.headers["x-amadeus-voice"],v.secret)
            return httpx.Response(200,content=wav)
        v.secret = "fixture"
        client=httpx.AsyncClient
        with patch.object(voice.httpx,"AsyncClient",lambda **kw:client(transport=httpx.MockTransport(fake),**kw)):
            self.assertEqual(await v.speak("確認。","neutral"),wav)
            self.assertEqual(await v.speak("確認。","neutral",AsyncMock(return_value=True)),b"")
            v.start.assert_awaited_once()

