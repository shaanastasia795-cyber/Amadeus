"""SQLite contention and digest invalidation, using disposable profiles only."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
import sqlite3
import tempfile
from threading import Barrier
import unittest
from unittest.mock import patch

import numpy as np

from core import consolidation, semantic
from core.memory import Memory
from core.studio import Studio


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.studio = Studio(self.home / "profile.db")

    def test_wal_persists_and_normal_is_set_on_each_connection(self):
        standalone = Memory(self.home / "memory.db")
        for connect in (standalone._connection, self.studio.db, self.studio.memory._connection):
            with self.subTest(connect=connect), connect() as db:
                self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "wal")
                self.assertEqual(db.execute("PRAGMA synchronous").fetchone()[0], 1)
                self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone()[0], 1)

    def test_unsupported_journal_modes_keep_the_connection_usable(self):
        path = self.home / "readonly.db"
        db = sqlite3.connect(path)
        db.execute("CREATE TABLE sample(value)")
        db.close()
        readonly = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
        with patch.object(sqlite3, "connect", return_value=readonly), \
                self.studio.memory._connection(initialize=True) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM sample").fetchone()[0], 0)
        with Memory(":memory:")._connection(initialize=True) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "memory")

    def test_idle_poll_needs_no_write_lock(self):
        self.studio.add_reminder("喝水", 20, now=10)
        with self.studio.db() as writer, self.studio.db() as reader:
            writer.execute("BEGIN IMMEDIATE")
            reader.execute("PRAGMA busy_timeout=0")
            with patch.object(self.studio, "db", return_value=reader):
                self.assertIsNone(self.studio.due(19))
        self.assertEqual(self.studio.contact_revision, 0)

    def test_two_pollers_can_only_claim_one_reminder_once(self):
        self.studio.add_reminder("喝水", 20, now=10)
        connect = self.studio.db
        both_ready = Barrier(2, timeout=5)

        @contextmanager
        def synchronized():
            def authorize(action, arg, *_):
                # Both connections must have selected the same pending row before either writes.
                if action == sqlite3.SQLITE_TRANSACTION and arg == "BEGIN":
                    both_ready.wait()
                return sqlite3.SQLITE_OK

            with connect() as db:
                db.set_authorizer(authorize)
                yield db

        with patch.object(self.studio, "db", synchronized), ThreadPoolExecutor(2) as pool:
            results = list(pool.map(self.studio.due, [20, 20]))
        self.assertEqual(results.count(None), 1)
        self.assertEqual(self.studio.history(), [result for result in results if result])
        self.assertEqual(self.studio.contact_revision, 1)
        self.assertIsNone(self.studio.due(21))

    def test_failed_message_rolls_back_claim(self):
        self.studio.add_reminder("喝水", 20, now=10)
        with patch.object(self.studio, "log", side_effect=sqlite3.OperationalError), \
                self.assertRaises(sqlite3.OperationalError):
            self.studio.due(20)
        self.assertEqual(self.studio.contact_revision, 0)
        self.assertEqual(self.studio.due(21)["origin"], "reminder")

    def test_mutations_during_clustering_cannot_restore_stale_digests(self):
        memory = self.studio.memory
        pairs = {kind: [memory.add(f"{kind} {i}", kind)["id"] for i in range(2)]
                 for kind in ("goal", "episode", "preference", "fact")}
        vector = np.zeros(semantic.DIM, dtype="<f4")
        vector[0] = 1
        with self.studio.db() as db:
            db.executemany("INSERT INTO memory_vectors VALUES(?,'mock',?)",
                           ((key, vector.tobytes()) for key in pairs["goal"] + pairs["episode"]))

        einsum = np.einsum

        def during_clustering(*args):
            with self.studio.db() as writer:
                writer.execute("PRAGMA busy_timeout=0")
                writer.execute("UPDATE memories SET state='completed' WHERE id=?", (pairs["goal"][0],))
            memory.update(pairs["episode"][0], "改写后的经历", 3)
            memory.delete(pairs["preference"][0])
            return einsum(*args)

        with patch.object(semantic, "status", return_value={"model": "mock"}), \
                patch.object(np, "einsum", side_effect=during_clustering) as cluster:
            consolidation.rebuild(memory)
            cluster.assert_called_once()
        digest, = consolidation.recent(memory)
        self.assertTrue(digest["content"].startswith("个人资料"))
        with self.studio.db() as db:
            self.assertEqual({r[0] for r in db.execute("SELECT memory_id FROM digest_members")},
                             set(pairs["fact"]))
        memory.delete(pairs["fact"][0])
        self.assertFalse(consolidation.recent(memory))
