"""A process exit leaves only committed messages and no stale stream."""
import unittest

import test_desktop_engine


class DesktopRecoveryTest(unittest.TestCase):
    def test_crash_during_stream_and_handshake_after_restart(self):
        pipe = test_desktop_engine.DesktopEngineTest()
        self.addCleanup(pipe.doCleanups)
        pipe.setUp()
        pipe.start(stub=True)
        pipe.send("reset", id=17)
        self.assertEqual(pipe.receive(), {"type": "ready", "id": 17})
        pipe.send("op", data={"op": "say", "text": "这句只应出现一次。"})
        accepted = pipe.event("accepted")["message"]
        pipe.event("delta")
        pipe.proc.kill()
        pipe.proc.wait(timeout=10)

        pipe.start()
        pipe.send("reset", id=18)
        self.assertEqual(pipe.receive(), {"type": "ready", "id": 18})
        pipe.send("request", id=19, path="/api/state")
        self.assertEqual(pipe.response(19)["session"], accepted["session"])
        pipe.send("request", id=20, path="/api/history")
        self.assertEqual(pipe.response(20), [accepted])
        pipe.send("op", data={"op": "say", "text": "继续吧。"})
        self.assertEqual(pipe.event("accepted")["turn"], 1)
        pipe.event("done")
        pipe.stop()
