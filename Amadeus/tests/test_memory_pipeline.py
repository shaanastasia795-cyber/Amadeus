"""Exercise the desktop IPC and a local synthetic Chat Completions provider."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import time
import unittest

import test_desktop_engine


class LocalProvider(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        if self.path != "/v1/chat/completions":
            self.send_error(404)
            return
        req = json.loads(self.rfile.read(int(self.headers["content-length"])))
        self.server.received.append(req)
        if req["stream"]:
            content = "EMOTION: happy\nZH: 我答应下次陪你整理这些贝壳。\nJA: 今度一緒に整理するわ。"
        else:
            data = json.loads(req["messages"][-1]["content"])
            items = []
            for i, kind in enumerate(["episode", "self", "relationship"]):
                row = data["messages"][i]
                items.append(dict(source_id=row["id"], evidence=row["zh"], action="add",
                                  importance=4, confidence=.95, kind=kind))
            content = json.dumps({"memories":items}, ensure_ascii=False)
        result = {"choices":[{"message":{"role":"assistant","content":content},"finish_reason":"stop"}]}
        body = json.dumps(result,ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class Pipeline(unittest.TestCase):
    def test_opt_in_chat_analysis_restart_and_recall(self):
        mock = ThreadingHTTPServer(("127.0.0.1",0), LocalProvider)
        mock.received = []
        thread = threading.Thread(target=mock.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(mock.server_close)
        self.addCleanup(mock.shutdown)
        pipe = test_desktop_engine.DesktopEngineTest()
        self.addCleanup(pipe.doCleanups)
        pipe.setUp()
        pipe.start()

        def api(path,method="GET",data=None):
            pipe.send("request",id=7,path="/api/"+path,method=method,
                      body=json.dumps(data,ensure_ascii=False) if data is not None else None)
            return pipe.response(7)

        def say(text):
            pipe.send("op",data={"op":"say","text":text})
            pipe.event("accepted")
            pipe.event("delta")
            pipe.event("done")

        state = api("connection","PUT",dict(model="synthetic",base=f"http://127.0.0.1:{mock.server_port}"))
        self.assertFalse(state["prefs"]["reflect"])
        self.assertFalse(mock.received)
        api("preferences","PUT",state["prefs"] | {"reflect":True})
        for text in ["每到冬天就会去海边捡贝壳。","咱们给这个习惯起名叫冬日采集。",
                     "沿着海岸线走，能看到好多海鸥。","冬天的海边特别安静。"]:
            say(text)
        deadline = time.monotonic() + 16
        while api("memory/status")["pending"] and time.monotonic() < deadline:
            time.sleep(.15)
        self.assertEqual(sum(not p["stream"] for p in mock.received),1)
        records = api("memories")
        self.assertEqual({r["kind"] for r in records},{"episode","relationship","self"})
        self.assertTrue(all(r["origin"]=="model" for r in records))
        self.assertTrue(api("memory/status")["available"])
        api("session","POST")
        pipe.stop()
        pipe.start()
        say("我们之前给那个习惯取了什么名字？")
        self.assertIn("冬日采集",mock.received[-1]["messages"][-1]["content"])
        api("memories","DELETE")
        self.assertEqual(api("memory/status")["pending"],0)
        self.assertEqual(api("memory/status")["indexed"],0)
        self.assertFalse(api("memories?archived=true"))
        pipe.stop()
