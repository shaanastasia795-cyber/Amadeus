"""Long-lived profiles. Only synthetic records in a disposable local database."""

import asyncio
import tempfile
import time
import tracemalloc
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import numpy as np

from core import consolidation, embedding, semantic
from core.memory_worker import MemoryWorker
from core.studio import Studio


class Profiles(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.studio = Studio(Path(directory) / "profile.db")
        self.memory = self.studio.memory

    def populate(self, size):
        # Deliberately tie all timestamps to test the id tie-breaker.
        now = time.time()
        with self.studio.db() as db:
            db.executemany("""INSERT INTO memories
                (content,kind,importance,fingerprint,created_at,updated_at,magnitude)
                VALUES(?,'episode',3,?,?,?,1)""",
                ((f"事件{i} " + "文" * 400, f"事件{i}", now, now) for i in range(1, size + 1)))

    def test_active_archive_and_mixed_pages_are_stable(self):
        self.populate(12)
        with self.studio.db() as db:
            db.execute("UPDATE memories SET state='completed' WHERE id IN (1,6)")
            db.execute("UPDATE memories SET state='superseded' WHERE id=10")
        with patch.object(self.memory, "_public", side_effect=AssertionError("loaded full record")):
            self.assertEqual(self.memory.count(), 9)

        def ids(*args, **kwargs):
            return [item["id"] for item in self.memory.list(*args, **kwargs)]

        self.assertEqual(ids(limit=3), [12, 11, 9])
        self.assertEqual(ids(limit=3, offset=3), [8, 7, 5])
        self.assertEqual(ids("事件１", limit=2, offset=1), [11])
        self.assertEqual(ids(archived_only=True), [10, 6, 1])
        self.assertEqual(ids("事件1", archived=True, archived_only=True), [10, 1])
        self.assertEqual(ids(archived=True), ids() + [10, 6, 1])
        self.assertEqual(ids(limit=0), [])
        self.assertEqual(ids(limit=10, offset=30), [])
        for args in ({"limit": -1}, {"offset": -1}, {"offset": 1.5}):
            with self.assertRaises(ValueError):
                ids(**args)
        self.memory.clear()
        self.assertEqual(self.memory.count(), 0)

    def test_broad_recall_keeps_old_high_priority_items_without_loading_every_text(self):
        self.populate(5000)
        with self.studio.db() as db:
            db.execute("UPDATE memories SET importance=5 WHERE id IN (1,2)")
            db.execute("UPDATE memories SET state='completed' WHERE id=2")
        trace = not tracemalloc.is_tracing()
        if trace:
            tracemalloc.start()
        try:
            items = self.memory.recall("你还记得什么？", limit=3)
            if trace:
                self.assertLess(tracemalloc.get_traced_memory()[1], 1_000_000)
        finally:
            if trace:
                tracemalloc.stop()
        self.assertEqual([item["id"] for item in items], [1, 5000, 4999])

    def test_sparse_matches_ignore_archives_before_trimming_to_candidates(self):
        self.populate(1000)
        with self.studio.db() as db:
            db.execute("UPDATE memories SET state='completed' WHERE id>500")
            db.execute("INSERT INTO memory_terms SELECT id,'事件',1 FROM memories")
            db.execute("INSERT INTO memory_terms SELECT id,'稀有',1 FROM memories WHERE id IN (1,501)")
        hits = self.memory.recall("事件稀有", limit=3, dense=False)
        self.assertEqual([item["id"] for item in hits], [1, 500, 499])

    def test_dense_top_32_include_late_matches_and_preserve_ties(self):
        self.populate(1026)
        vs = np.zeros((1026, semantic.DIM), dtype="<f4")
        vs[:, 0] = .5
        vs[1025, 0] = .9
        vs[512, 0] = .8
        with self.studio.db() as db:
            db.executemany("INSERT INTO memory_vectors VALUES(?,'mock',?)",
                           ((i + 1, v.tobytes()) for i, v in enumerate(vs)))
        query = np.zeros((1, semantic.DIM), dtype="<f4")
        query[0, 0] = 1
        with patch.object(semantic, "status", return_value={"available": True, "model": "mock"}), \
                patch.object(embedding, "encode", return_value=query):
            self.assertEqual(list(semantic.nearest(self.memory, "合成查询")), [1026, 513, *range(1, 31)])


class Maintenance(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.studio = Studio(Path(directory) / "profile.db")
        self.worker = MemoryWorker(self.studio)

    def test_worker_polls_queue_without_scanning_old_chat(self):
        connect = self.studio.db
        with connect() as db:
            db.executemany("""INSERT INTO messages(session,role,zh,ja,emotion,origin,created_at)
                               VALUES('old','user',?,'','neutral','keyboard',1)""",
                           ((f"旧发言{i}",) for i in range(5000)))
        recent = self.studio.log("user", "待整理", now=time.time() - 60)

        @contextmanager
        def limited_db():
            with connect() as db:
                # Abort if an idle poll reads even one instruction per old message.
                db.set_progress_handler(lambda: 1, 5000)
                yield db

        with patch.object(self.studio, "db", limited_db), patch.object(self.worker, "enabled", return_value=True):
            self.assertEqual(self.worker._batch(time.time()), [])
            self.worker.enqueue(recent)
            self.assertEqual([r["id"] for r in self.worker._batch(time.time())], [recent["id"]])

    async def test_local_failure_retries_without_new_chat_then_recovers(self):
        self.studio.memory.add("纸飞机")
        self.studio.memory.add("纸船")
        with patch.object(semantic, "index", return_value=0), \
                patch.object(consolidation, "rebuild", side_effect=OSError("private")) as rebuild:
            with self.assertLogs("amadeus", level="WARNING") as logs:
                await self.worker.maintain()
                delay = self.worker.due - time.monotonic()
                await self.worker.maintain()
            self.assertNotIn("private", str(logs.output))
            self.assertEqual(rebuild.call_count, 2)
            self.assertGreater(delay, 2)
            self.assertGreater(self.worker.due - time.monotonic(), delay)
        with patch.object(semantic, "index", return_value=0):
            await self.worker.maintain()
        self.assertIsNone(self.worker.due)
        self.assertTrue(consolidation.recent(self.studio.memory))

    async def test_broken_index_keeps_local_summaries_and_schedules_retry(self):
        self.studio.memory.add("纸飞机")
        self.studio.memory.add("纸船")
        with patch.object(semantic, "index", side_effect=RuntimeError("private")), \
                self.assertLogs("amadeus", level="WARNING") as logs:
            await self.worker.maintain()
        self.assertNotIn("private", str(logs.output))
        self.assertTrue(consolidation.recent(self.studio.memory))
        self.assertGreater(self.worker.due, time.monotonic())

    async def test_transient_startup_error_does_not_kill_worker(self):
        resumed = asyncio.Event()

        async def reflect():
            resumed.set()

        with patch.object(self.worker, "enabled", side_effect=[OSError("private"), False]), \
                patch.object(self.worker, "reflect", reflect), self.assertLogs("amadeus", level="WARNING"):
            self.worker.wake.set()
            job = asyncio.create_task(self.worker.run())
            try:
                await asyncio.wait_for(resumed.wait(), 2)
            finally:
                job.cancel()
                await asyncio.gather(job, return_exceptions=True)
        self.assertEqual(self.worker.revision, 1)
