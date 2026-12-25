"""Exercise Windows proxy selection without using a live proxy or API."""
import asyncio
import os
import unittest
import urllib.request
from unittest.mock import patch

from core import brain


class ModelConnectionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, AMADEUS_API_BASE="https://service.invalid/v1",
                                     AMADEUS_MODEL="draft", AMADEUS_API_KEY="fixture-key",
                                     NO_PROXY="", no_proxy="", HTTPS_PROXY="http://proxy.invalid:1234"))
        self.proxy = "http://127.0.0.1:12345"
        self.registry = self.enterContext(patch.object(
            urllib.request, "getproxies_registry", return_value={"https": self.proxy}, create=True))
        self.bypass = self.enterContext(patch.object(
            urllib.request, "proxy_bypass_registry", return_value=False, create=True))

    def test_uses_only_local_windows_proxy_for_remote_https(self):
        remote = "https://service.invalid/v1"
        self.assertEqual(brain._system_proxy(remote), self.proxy)
        for url in ("http://localhost:8100", "https://localhost.", "https://model.local",
                    "https://127.0.0.1", "https://127.0.1.2", "https://[::1]:8123",
                    "https://[::ffff:127.0.0.1]", "https://192.168.1.5", "https://intranet"):
            with self.subTest(url=url):
                self.assertIsNone(brain._system_proxy(url))
        self.bypass.return_value = True
        self.assertIsNone(brain._system_proxy(remote))
        self.bypass.return_value = False
        with patch.dict(os.environ, no_proxy=".invalid"):
            self.assertIsNone(brain._system_proxy(remote))
        for proxy in ("", "socks4://localhost:1080", "http://other.invalid:9000",
                      "http://username:password@localhost:9000", "http://localhost:bad-port"):
            with self.subTest(proxy=proxy):
                self.registry.return_value = {"https": proxy}
                self.assertIsNone(brain._system_proxy(remote))
        self.registry.return_value = {}
        self.assertIsNone(brain._system_proxy(remote))

    async def test_chat_and_check_tunnel_to_same_target_without_sending_key_to_proxy(self):
        requests = []

        async def proxy(reader, writer):
            try:
                requests.append(await reader.readuntil(b"\r\n\r\n"))
                writer.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
                await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()

        async with await asyncio.start_server(proxy, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            self.registry.return_value = {"https": f"http://127.0.0.1:{port}"}
            self.assertEqual(brain._system_proxy(os.environ["AMADEUS_API_BASE"]),
                             self.registry.return_value["https"])
            for operation in (lambda: brain.complete([{"role": "user", "content": "private-message"}]),
                              lambda: brain.check_connection("https://service.invalid/v1", "draft", "fixture-key")):
                with self.assertRaisesRegex(brain.BrainError, "系统代理"):
                    await operation()
        self.assertEqual(len(requests), 2)
        for request in requests:
            self.assertTrue(request.startswith(b"CONNECT service.invalid:443 HTTP/1.1\r\n"))
            self.assertNotIn(b"fixture-key", request)
            self.assertNotIn(b"private-message", request)
