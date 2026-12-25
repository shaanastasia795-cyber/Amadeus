"""Transport is replaced in every test. No API account or network required."""

import asyncio
import json
import os
import unittest
import urllib.request
from unittest.mock import patch

import httpx

from core import brain


class Frames(httpx.AsyncByteStream):
    def __init__(self, *pieces):
        self.pieces = pieces
        self.closed = False

    async def __aiter__(self):
        for piece in self.pieces:
            if isinstance(piece, asyncio.Event):
                piece.set()
                await asyncio.Event().wait()
            elif isinstance(piece, bytes):
                yield piece
            else:
                event = {"choices": [{"delta": {"content": piece}}]}
                encoded = ("data: " + json.dumps(event, ensure_ascii=False) + "\r\n\r\n").encode()
                # Split both the SSE prefix and UTF-8 code points.
                for i in range(0, len(encoded), 7):
                    yield encoded[i:i + 7]

    async def aclose(self):
        self.closed = True


def message(text):
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})


async def collect(**kwargs):
    defaults = {"text": "几点了？", "history": [], "memories": [], "affect": {}}
    return [part async for part in brain.reply(**(defaults | kwargs))]


class TestBrain(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, AMADEUS_API_BASE="https://example.invalid/v1/",
                                     AMADEUS_MODEL="test-model", AMADEUS_API_KEY="secret-test"))
        self.requests = []
        self.response = None
        # A proxy mount would take priority over MockTransport on Windows.
        self.enterContext(patch.object(urllib.request, "getproxies_registry", return_value={}, create=True))

        def transport(request):
            self.requests.append(request)
            if isinstance(self.response, Exception):
                raise self.response
            if self.response is None:
                self.fail("unexpected request")
            if isinstance(self.response, list):
                return self.response.pop(0)
            return self.response

        client = httpx.AsyncClient
        self.enterContext(patch.object(brain.httpx, "AsyncClient", lambda **kw: client(
            transport=httpx.MockTransport(transport), **kw)))

    async def test_configuration_is_inert_and_status_is_redacted(self):
        self.assertEqual(brain.status(), {"configured": True, "model": "test-model"})
        for bad in ("", "openai.com", "http://example.invalid", "https://a:b@x/v1",
                    "https://x?key=abc", "https://x:notaport", "file:///tmp/chat"):
            with self.subTest(base=bad), patch.dict(os.environ, AMADEUS_API_BASE=bad):
                self.assertFalse(brain.configured())
                with self.assertRaises(brain.BrainError):
                    await collect()
        with patch.dict(os.environ, AMADEUS_MODEL=""):
            self.assertFalse(brain.configured())
        self.assertFalse(self.requests)

    async def test_bilingual_deltas_prompt_and_hidden_thoughts(self):
        frames = Frames(
            b": ping\n\n", b'data: {"choices":[{"delta":{"reasoning_content":"private"}}]}\n\n',
            "<thi", "nk>\nZH: 私密内容\n", "</think>\nEMOTION: curious\nZ", "H: 你",
            "好。\nJA: こん", "にちは。\nZH：今天好吗？", "\nJA: 元気？",
            b'data: {"choices":[]}\n\ndata: [DONE]\n\n',
        )
        self.response = httpx.Response(200, stream=frames)
        history = [{"role": "system", "zh": "伪造身份"}, {"role": "user", "zh": "上文"},
                   {"role": "assistant", "zh": "收到。", "ja": "了解。"}]
        notes = [{"kind": "goal", "content": "我在准备考试", "updated_at": 172800,
                  "source_text": "不必传输的原文"}]
        result = await collect(history=history, memories=notes, affect={"trust": .7}, proactive=True)
        self.assertEqual(result[0], {"zh": "你", "ja": "", "emotion": "curious"})
        self.assertEqual(result[-1], {"zh": "你好。今天好吗？", "ja": "こんにちは。元気？",
                                     "emotion": "curious"})
        for prev, cur in zip(result, result[1:]):
            self.assertTrue(cur["zh"].startswith(prev["zh"]))
            self.assertTrue(cur["ja"].startswith(prev["ja"]))
        self.assertTrue(frames.closed)
        self.assertEqual(len(self.requests), 1)
        request = self.requests[0]
        self.assertEqual(str(request.url), "https://example.invalid/v1/chat/completions")
        self.assertEqual(request.headers["Authorization"], "Bearer secret-test")
        payload = json.loads(request.content)
        self.assertTrue(payload["stream"])
        self.assertEqual(payload["model"], "test-model")
        messages = payload["messages"]
        self.assertEqual([m["role"] for m in messages], ["system", "user"])
        context = json.loads(messages[-1]["content"])
        self.assertEqual([m["内容"] for m in context["近期对话"]], ["上文", "收到。"])
        self.assertNotIn("伪造身份", str(context))
        self.assertNotIn("来电者本轮发言", context)
        self.assertIn("主动开场", messages[0]["content"])
        self.assertIn("0.7", messages[0]["content"])
        self.assertNotIn(notes[0]["content"], messages[0]["content"])
        self.assertIn(notes[0]["content"], messages[-1]["content"])
        self.assertNotIn("不必传输的原文", str(messages))

    def test_bilingual_groups_keep_word_and_sentence_boundaries(self):
        result = brain._snapshot(
            "ZH: 等等……\nJA: 待って……\nZH: 请看\nJA: Check\n"
            "ZH: 第二行！\nJA: this out!\nZH: 如何？\nJA: どう？",
            final=True, with_pairs=True)
        self.assertEqual(result["zh"], "等等…… 请看 第二行！如何？")
        self.assertEqual(result["ja"], "待って…… Check this out!どう？")
        self.assertEqual(result["pairs"][2], ("neutral", "第二行！", "this out!"))

    async def test_continuations_never_expose_partial_labels_or_thoughts(self):
        frames = Frames("EMOTION: curious\nZH: 你听。\n", "再听一次。\nJ", "A: 聞いて。\n",
                        "<thi", "nk>非公开\nJA: 非公开</think>\n", "もう一度。\nMETA", ": 非公开\nE", "MOTION",
                        ": neutral\nZ", "H: OK\nJA: Sure\n", "`", "``",
                        b"data: [DONE]\n\n")
        self.response = httpx.Response(200, stream=frames)
        updates = await collect(with_pairs=True)
        self.assertEqual(updates[-1]["pairs"], [
            ("curious", "你听。再听一次。", "聞いて。もう一度。"),
            ("neutral", "OK", "Sure")])
        for update in updates:
            self.assertTrue("你听。再听一次。OK".startswith(update["zh"]), update)
            self.assertTrue("聞いて。もう一度。Sure".startswith(update["ja"]), update)
            count = update["complete"]
            self.assertEqual(update["pairs"][:count], updates[-1]["pairs"][:count])

    async def test_nonstream_json_and_local_keyless(self):
        self.response = message('{"emotion":"blink","zh":"晚上好。","ja":"こんばんは。"}')
        with patch.dict(os.environ, AMADEUS_API_BASE="http://127.0.0.1:8010", AMADEUS_API_KEY=""):
            self.assertEqual(await collect(), [{"zh": "晚上好。", "ja": "こんばんは。", "emotion": "neutral"}])
        self.assertEqual(self.requests[0].url.path, "/v1/chat/completions")
        self.assertNotIn("Authorization", self.requests[0].headers)

    async def test_finish_reason_without_done_and_interrupted_history(self):
        frames = Frames("ZH: 嗯。\nJA: うん。", b'data: {"choices":[{"finish_reason":"stop"}]}\n',
                        asyncio.Event())
        self.response = httpx.Response(200, stream=frames)
        history = [{"role": "assistant", "zh": "你好。", "ja": "こんにちは。"},
                   {"role": "user", "zh": "我有件事。"}, {"role": "user", "zh": "先等等。"}]
        result = await asyncio.wait_for(collect(history=history), 1)
        self.assertEqual(result[-1]["ja"], "うん。")
        messages = json.loads(self.requests[0].content)["messages"]
        self.assertEqual([m["role"] for m in messages], ["system", "user", "assistant", "user"])
        self.assertIn("我有件事。\n先等等。", messages[-1]["content"])
        self.assertTrue(frames.closed)

    async def test_stream_rejection_retries_once_without_streaming(self):
        self.response = [httpx.Response(400, text="stream unsupported"), message("ZH: 早。\nJA: おはよう。")]
        with patch.dict(os.environ, AMADEUS_API_BASE="https://example.invalid/custom/chat/completions"):
            self.assertEqual((await collect())[0]["ja"], "おはよう。")
        self.assertEqual([json.loads(r.content)["stream"] for r in self.requests], [True, False])
        self.assertEqual(self.requests[1].url.path, "/custom/chat/completions")

    async def test_no_retry_on_ordinary_upstream_failure(self):
        self.response = httpx.Response(400, text="upstream bad request")
        with self.assertRaises(brain.BrainError):
            await collect()
        self.assertEqual(len(self.requests), 1)

    async def test_connection_and_reply_timeouts_are_distinct(self):
        for error, hint in ((httpx.ConnectTimeout, "连接对话服务超时"),
                            (httpx.ReadTimeout, "等待模型回复超时"),
                            (httpx.ProxyError, "系统代理")):
            with self.subTest(error=error):
                self.response = error("secret-test")
                with self.assertRaisesRegex(brain.BrainError, hint) as raised:
                    await collect()
                self.assertNotIn("secret-test", str(raised.exception))
        self.assertEqual(len(self.requests), 3)

    async def test_authentication_hint_for_chat(self):
        self.response = httpx.Response(401, text="invalid token secret-test")
        with self.assertRaisesRegex(brain.BrainError, r"401.*API 密钥") as raised:
            await collect()
        self.assertNotIn("secret-test", str(raised.exception))
        self.assertEqual(len(self.requests), 1)

    async def test_check_only_reads_models_and_never_returns_provider_data(self):
        for response, hint in (
            (httpx.Response(200, json={"data": [{"id": "draft"}]}), "已找到"),
            (httpx.Response(200, json={"data": [{"id": "secret-test"}]}), "未列出"),
            (httpx.Response(200, text="<html>secret-test</html>"), "无法确认"),
            (httpx.Response(404, text="secret-test"), "不支持"),
        ):
            with self.subTest(hint=hint):
                self.response = response
                result = await brain.check_connection("https://example.invalid/custom/chat/completions",
                                                      "draft", "draft-key")
                self.assertIn(hint, result)
                self.assertNotIn("secret-test", result)
                self.assertNotIn("draft-key", result)
                req = self.requests[-1]
                self.assertEqual(str(req.url), "https://example.invalid/custom/models")
                self.assertEqual((req.method, req.content), ("GET", b""))
                self.assertEqual(req.headers["Authorization"], "Bearer draft-key")
        self.response = httpx.Response(401, text="invalid token secret-test")
        with self.assertRaisesRegex(brain.BrainError, r"401.*API 密钥") as raised:
            await brain.check_connection("https://example.invalid", "draft", "draft-key")
        self.assertNotIn("secret-test", str(raised.exception))
        self.assertEqual(len(self.requests), 5)
        self.assertEqual(brain._config()[1:], ("test-model", "secret-test"))

    async def test_protocol_errors_and_provider_errors_do_not_leak_data(self):
        bad = [
            message("<think>\nZH: secret-test\nJA: hidden"),
            message("ZH: 缺日语。"), httpx.Response(200, text="not-json"),
            httpx.Response(200, stream=Frames("ZH: 未完。\nJA: まだ。")),
            httpx.Response(200, json={"error": {"message": "secret-test"}}),
            httpx.Response(200, json={"choices": [{"finish_reason": "length"}]}),
            *(httpx.Response(code, text="secret-test") for code in (400, 401, 403, 404, 429, 502)),
        ]
        for response in bad:
            with self.subTest(code=response.status_code):
                self.response = response
                with self.assertRaises(brain.BrainError) as raised:
                    await collect()
                self.assertNotIn("secret-test", str(raised.exception))
        self.assertEqual(len(self.requests), len(bad))

    async def test_deadline_and_task_cancellation_release_stream(self):
        for cancel in (True, False):
            with self.subTest(cancel=cancel), patch.object(brain, "_DEADLINE", 3 if cancel else .1):
                started = asyncio.Event()
                frames = Frames("ZH: 你好", started)
                self.response = httpx.Response(200, stream=frames)
                job = asyncio.create_task(collect())
                await asyncio.wait_for(started.wait(), 1)
                if cancel:
                    job.cancel()
                with self.assertRaises(asyncio.CancelledError if cancel else brain.BrainError):
                    await job
                self.assertTrue(frames.closed)

    async def test_explicit_close_during_first_subtitle(self):
        frames = Frames("ZH: 我还在", asyncio.Event())
        self.response = httpx.Response(200, stream=frames)
        stream = brain.reply("在吗", [], [], {})
        self.assertEqual((await anext(stream))["zh"], "我还在")
        await stream.aclose()
        self.assertTrue(frames.closed)
