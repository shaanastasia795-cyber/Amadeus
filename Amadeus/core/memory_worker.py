"""Opt-in asynchronous reflection and offline maintenance for one desktop profile."""

import asyncio
import hashlib
import logging
import os
import time

from . import brain, consolidation, learning, reflection, semantic
from .memory import _SECRET

log = logging.getLogger("amadeus")


def provider():
    # A job created for one provider must not be sent to a different provider
    # after a restart or change of environment. No API key is retained here.
    address = [os.getenv(k, "").strip() for k in ("AMADEUS_API_BASE", "AMADEUS_MODEL")]
    return hashlib.sha256("\n".join(address).encode("utf8")).hexdigest()


class MemoryWorker:
    def __init__(self, studio):
        self.studio = studio
        self.memory = studio.memory
        self.local = "等待本地整理"
        self.remote = ""
        self.due = time.monotonic() + 3
        self.local_failures = 0
        self.wake = asyncio.Event()
        self.revision = 0

    def enabled(self):
        prefs = self.studio.prefs()
        return prefs["reflect"] and prefs["auto_memory"] and prefs["use_memory"] and brain.configured()

    def changed(self, immediate=False):
        self.due = time.monotonic() + (0 if immediate else 15)
        if immediate:
            self.local = "已提交本地整理"
        self.wake.set()

    def reset(self):
        self.revision += 1
        self.remote = ""
        with self.studio.db() as db:
            db.execute("DELETE FROM analysis_queue")

    def enqueue(self, message):
        self.changed()
        if (not self.enabled() or message["role"] not in ("user", "assistant")
                or _SECRET.search(message["zh"]) or reflection._blocked(message["zh"])):
            return
        with self.studio.db() as db:
            db.execute("INSERT OR IGNORE INTO analysis_queue(message_id,provider) VALUES(?,?)",
                       (message["id"], provider()))
        return self.revision

    def status(self):
        with self.studio.db() as db:
            pending = db.execute("SELECT count(*) FROM analysis_queue").fetchone()[0]
        api = self.remote or ("等待空闲时分析" if pending else "API 整理已开启")
        return dict(semantic.counts(self.memory), pending=pending,
                    analysis=self.local + (" · " + api if self.enabled() else ""),
                    summaries=consolidation.recent(self.memory))

    async def maintain(self):
        # Coalesce rapid writes. Recheck edits between small CPU batches.
        self.local = "正在建立本地索引"
        self.due = None
        failed = False
        try:
            if self.studio.prefs()["use_memory"] and await asyncio.to_thread(semantic.index, self.memory, 8) == 8:
                self.due = time.monotonic() + .2
                return
        except Exception as exc:
            failed = True
            log.warning("Local indexing failed: %s", type(exc).__name__)
        # Summaries can still be built from plain text if inference failed.
        try:
            await asyncio.to_thread(consolidation.rebuild, self.memory)
        except Exception as exc:
            failed = True
            log.warning("Local summaries failed: %s", type(exc).__name__)
        if failed:
            self.local = "本地整理未完成，已保留原文，稍后重试"
            delays = (15, 60, 300)
            retry = time.monotonic() + delays[self.local_failures]
            self.local_failures = min(self.local_failures + 1, len(delays) - 1)
            # An explicit request made during the failed job takes priority.
            if self.due is None or self.due > retry:
                self.due = retry
        else:
            self.local_failures = 0
            self.local = "本地整理完成" if semantic.status()["available"] else "向量模型未就绪，使用关键词检索"

    def _batch(self, now):
        with self.studio.db() as db:
            db.execute("DELETE FROM analysis_queue WHERE provider<>?", (provider(),))
            # Order by the queue key so SQLite walks pending work, not the
            # entire transcript on every idle poll.
            rows = db.execute("""SELECT m.*,q.attempts,q.retry_at FROM analysis_queue q
                  JOIN messages m ON m.id=q.message_id ORDER BY q.message_id LIMIT 12""").fetchall()
        if not rows or rows[0]["retry_at"] > now:
            return []
        batch = [dict(r) for r in rows if r["session"] == rows[0]["session"]]
        if len(batch) < 8 and len(batch) == len(rows) and now - batch[-1]["created_at"] < 18:
            return []
        return batch

    def _known(self, batch):
        # Send only relevant records, including those just extracted offline.
        # Exclude unrelated recent entries and the automatic name fallback.
        query = " ".join(m["zh"] for m in batch if m["role"] == "user")
        hits = self.memory.recall(query[-450:], 9, profile=False) if query else []
        ids = [m["id"] for m in batch]
        places = ",".join("?" for _ in ids)
        with self.studio.db() as db:
            recent = db.execute(f"""SELECT * FROM memories INDEXED BY memories_by_source WHERE state='active'
                AND source_id IN ({places}) ORDER BY updated_at DESC LIMIT 12""", ids).fetchall()
        if any(m["role"] == "assistant" for m in batch):
            assistant = " ".join(m["zh"] for m in batch if m["role"] == "assistant")
            if assistant.strip():
                hits.extend(m for m in self.memory.recall(assistant[-360:], 6, profile=False) if m["kind"] == "self")
        known = {r["id"]: r for r in hits}
        known.update({r["id"]: self.memory._public(r) for r in recent})
        return list(known.values())

    async def reflect(self):
        if not self.enabled():
            return
        batch = self._batch(time.time())
        if not batch:
            return
        rev = self.revision
        signature = provider()

        def current():
            if rev != self.revision or not self.enabled() or signature != provider():
                return False
            with self.studio.db() as db:
                return bool(db.execute("SELECT 1 FROM analysis_queue WHERE message_id=?",
                                       (batch[0]["id"],)).fetchone())

        self.remote = "正在分析新对话"
        try:
            known = await asyncio.to_thread(self._known, batch)
            if not current():
                return
            result = await reflection.analyze(batch, known)
            if not current():
                return
            if learning.commit(self.memory, batch, known, result):
                self.remote = "已整理新对话"
                self.changed(True)
        except Exception as exc:
            # Never log raw provider responses or the text of a conversation.
            if not current():
                return
            log.warning("Memory analysis failed: %s", type(exc).__name__)
            with self.studio.db() as db:
                db.executemany("""UPDATE analysis_queue SET attempts=attempts+1,retry_at=?
                    WHERE message_id=?""", ((time.time() + 60 * (r["attempts"]+1), r["id"]) for r in batch))
                skipped = db.execute("DELETE FROM analysis_queue WHERE attempts>=3").rowcount
            self.remote = ("分析失败，已跳过这批对话" if skipped else "分析失败，稍后重试")

    async def run(self):
        initializing = True
        while True:
            try:
                if initializing:
                    if not self.enabled():
                        self.reset()
                    initializing = False
                if self.due is not None and self.due <= time.monotonic():
                    await self.maintain()
                await self.reflect()
            except Exception as exc:
                log.warning("Memory worker: %s", type(exc).__name__)
                self.local = "本次整理未完成，记忆原文仍已保存"
                if initializing:
                    self.due = time.monotonic() + 3
            delay = 3 if self.due is None else min(3, max(.2, self.due - time.monotonic()))
            try:
                await asyncio.wait_for(self.wake.wait(), delay)
                self.wake.clear()
            except asyncio.TimeoutError:
                pass
