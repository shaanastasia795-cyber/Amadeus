"""Accelerate a synthetic profile's clock. Does not use the API, microphone or personal data."""
import json
from pathlib import Path
import statistics
import sys
import tempfile
import time
import tracemalloc
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core import performance
from core.studio import Studio


def simulate(path):
    days, turns = 90, 12
    now = time.time() - days * 86400
    clock = SimpleNamespace(time=lambda: now)
    db = Studio(path)
    db.put("prefs", dict(continuity=True, reply_length="short", banter="less", questions="less"))
    cues = performance.plan([("neutral", "先核对记录吧。", "記録を確認しましょう。")])
    first = None
    restarts = 0
    with patch("core.studio.time", clock), patch("core.memory.time", clock):
        for day in range(days):
            if day and day % 10 == 0:
                db.new_session()
            if day % 5 == 0:
                session = db.get("session")
                db = Studio(path)
                assert db.get("session") == session and db.dialogue_state()["banter"] == "less"
                restarts += 1
            db.add_reminder(f"整理第{day+1}次实验", now+60)
            for turn in range(turns):
                text = "我叫小澄。" if not day and not turn else f"记录第{day+1}天第{turn+1}次观测。"
                data = db.accept(text, "keyboard", defer_recall=True)
                before = data["message"]["id"]
                history = db.history(prompt=True, before=before)
                if not turn:
                    assert not history
                    notes = db.previous_exchange(before, now)
                    assert bool(notes) == bool(day % 10)
                    if notes:
                        assert f"第{day}天第12次观测" in notes[0]["content"]
                assert len(history) <= 16
                msg = db.finish("先核对记录吧。", "記録を確認しましょう。", "neutral", cues=cues)
                first = first or msg["id"]
                now += 120
                if not turn:
                    assert db.due(now)["origin"] == "reminder"
                    assert db.due(now) is None
            now += 26*3600 - turns*120
    assert len(db.sessions()) == days//10 and not db.reminders()
    assert db.playback(first) == cues
    assert "小澄" in str(db.memory.recall("我的名字", dense=False))
    with db.db() as conn:
        count = conn.execute("SELECT count(*) FROM messages").fetchone()[0]
        assert count == days*(2*turns+1)
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    return dict(simulatedSessions=len(db.sessions()), simulatedTurns=days*turns, remindersDeliveredOnce=days,
                reopenCount=restarts, messages=count, crossDayResumes=days-len(db.sessions()),
                historyLimit=16, firstPlaybackPreserved=True, databaseIntegrity="ok")


def scale(path):
    studio = Studio(path)
    now = time.time()
    with studio.db() as conn:
        conn.executemany("""INSERT INTO memories
            (content,kind,importance,fingerprint,created_at,updated_at,magnitude)
            VALUES(?,'episode',3,?,?,?,1)""",
            ((f"样本{i} " + "文"*400, f"样本{i}", now, now) for i in range(15000)))
    memory = studio.memory
    assert memory.count() == 15000
    def median_ms(fn):
        values = []
        for _ in range(5):
            t = time.perf_counter()
            fn()
            values.append((time.perf_counter()-t)*1000)
        return round(statistics.median(values), 2)
    result = dict(memories=memory.count(), readAllMs=median_ms(memory.list),
                  countMs=median_ms(memory.count), first50Ms=median_ms(lambda: memory.list(limit=50)))
    tracemalloc.start()
    hits = memory.recall("你还记得什么？", limit=3)
    result["broadRecallPythonPeakBytes"] = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert [row["id"] for row in hits] == [15000,14999,14998]
    return result


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as home:
        report = dict(simulation=simulate(Path(home)/"turns.db"), scale=scale(Path(home)/"scale.db"))
    out = ROOT / "qa/v100"
    out.mkdir(parents=True, exist_ok=True)
    (out/"longevity.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    print(json.dumps(report))
