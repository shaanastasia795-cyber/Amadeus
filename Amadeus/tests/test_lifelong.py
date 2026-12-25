"""The memory lifecycle, with no network calls or user profile access."""

import asyncio
import json
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, patch

from core import brain, consolidation, embedding, learning, semantic
from core.memory_worker import MemoryWorker
from core.studio import Studio


class Lifelong(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.studio = Studio(self.home / "记忆.db")
        self.worker = MemoryWorker(self.studio)
        self.memory = self.studio.memory

    async def test_upgrade_existing_database_without_replaying_history(self):
        path = self.home / "older.db"
        db = sqlite3.connect(path)
        db.executescript("""CREATE TABLE memories(
            id INTEGER PRIMARY KEY AUTOINCREMENT,content TEXT NOT NULL,kind TEXT NOT NULL,
            importance INTEGER NOT NULL, slot TEXT UNIQUE, fingerprint TEXT NOT NULL UNIQUE,
            source_id INTEGER,source_text TEXT,session_id TEXT,created_at REAL NOT NULL,
            updated_at REAL NOT NULL,magnitude REAL NOT NULL);
            INSERT INTO memories VALUES(19,'我喜欢船模','preference',4,NULL,'我喜欢船模',2,
            '我喜欢船模。','old',1700000000,1700000000,1);""")
        db.close()
        restored = Studio(path)
        restored.log("user", "我叫不该被重提的旧名字。")
        worker = MemoryWorker(Studio(path))
        self.assertEqual(worker.status()["pending"],0)
        self.assertEqual(worker.memory.list()[0]["id"],19)
        self.assertEqual(worker.memory.list()[0]["origin"],"rule")
        await worker.maintain()
        if embedding.status()["available"]:
            self.assertEqual(worker.status()["indexed"],1)
        self.assertEqual(len(worker.memory.list()),1)

    async def test_during_encoding_delete_and_rewrite_do_not_resurrect(self):
        import numpy as np
        one = self.memory.add("旧内容一")
        two = self.memory.add("旧内容二")
        def in_flight(texts):
            self.memory.delete(one["id"])
            self.memory.update(two["id"],"新内容",3)
            return np.ones((len(texts),1024),dtype=np.float32)
        with patch.object(embedding,"encode",in_flight), patch.object(embedding,"status",return_value=dict(
                model="mock",available=True)):
            self.assertEqual(await asyncio.to_thread(semantic.index, self.memory),2)
            self.assertEqual(semantic.counts(self.memory)["indexed"],0)
        self.assertEqual(self.memory.list()[0]["content"],"新内容")

    async def test_offline_change_omission_and_fallback(self):
        self.memory.observe("我喜欢喝咖啡。",1,"s")
        self.memory.observe("最近胃不太舒服，已经不喝咖啡了。",2,"s")
        self.memory.observe("别记住。我很喜欢可乐。",3,"s")
        self.assertEqual(len(self.memory.list()),1)
        self.assertEqual(len(self.memory.list(archived=True)),2)
        with patch.object(embedding,"status",return_value=dict(model="missing",available=False)):
            self.assertIn("不喝咖啡",self.memory.recall("咖啡喝不喝？")[0]["content"])
        self.memory.observe("忘掉咖啡。",4,"s")
        self.assertEqual(self.memory.list(archived=True),[])

    async def test_optout_delete_fields_and_clear_preserve_privacy(self):
        def say(text):
            return self.studio.accept(text,"keyboard",defer_recall=True)
        say("我叫小青，昨天终于把声音调好了。")
        for line in ("我喜欢红茶，不用保存。","不要再记录这些。我喜欢草莓。","我打算明天去面试，病历显示情绪异常。"):
            self.assertFalse(say(line)["changes"]["saved"])
        self.assertTrue(say("忘掉我的名字，不要再记录。")["notice"])
        self.assertNotIn("小青",str(self.memory.list(archived=True)))
        self.assertIn("声音",self.memory.list()[0]["content"])
        self.studio.put("prefs",dict(auto_memory=False,use_memory=False))
        self.studio.erase()
        self.assertFalse(say("我叫小青。")["changes"]["saved"])
        self.assertFalse(self.studio.prefs()["use_memory"])

    async def test_same_words_different_speaker(self):
        self.memory.add("我喜欢红茶","self")
        self.memory.observe("我喜欢红茶。",3,"session")
        self.assertEqual({r["kind"] for r in Studio(self.studio.path).memory.list()}, {"preference","self"})

    async def test_future_topic_not_cancelled_by_someone_else(self):
        self.studio.put("prefs",dict(proactive=True,quiet_from=0,quiet_to=0))
        for message in ("明天的面试取消了。","我明天不去面试了。","移除关于明天面试的记忆。"):
            self.memory.clear()
            self.memory.observe("明天去面试。",1,"s")
            self.memory.observe("朋友拿到offer了。",2,"s")
            due = self.memory.list()[0]["follow_at"]
            self.assertTrue(self.studio.next_topic(due+1,300))
            self.memory.observe(message,3,"s")
            self.assertIsNone(self.studio.next_topic(due+2,300),message)

    async def test_two_turn_automatic_episode_has_one_deletion_point(self):
        self.enable()
        first = self.queue("昨晚我在青岛通宵调试语音模型。")
        later = self.queue("今天终于调好了口型。")
        for msg in (first,later):
            self.memory.observe(msg["zh"],msg["id"],msg["session"])
        await self.analyze(self.item(later,"episode",
            context=[dict(source_id=first["id"],evidence=first["zh"])]))
        entry, = self.memory.list()
        self.assertEqual(entry["origin"],"model")
        self.memory.delete(entry["id"])
        self.assertFalse(self.memory.recall("青岛",dense=False))
        with self.studio.db() as db:
            self.assertFalse(db.execute("SELECT * FROM memory_evidence").fetchall())

    def enable(self):
        self.enterContext(patch.object(brain, "configured", return_value=True))
        self.studio.put("prefs", {"reflect": True})

    def queue(self, text, role="user"):
        row = self.studio.log(role, text, now=time.time()-30)
        self.worker.enqueue(row)
        return row

    def item(self, row, kind, **kw):
        return dict(dict(kind=kind, source_id=row["id"], evidence=row["zh"], action="add",
                         confidence=.93, importance=4), **kw)

    async def analyze(self, *items):
        with patch.object(brain, "complete", new=AsyncMock(return_value=json.dumps(items, ensure_ascii=False))) as api:
            await self.worker.reflect()
            return api

    async def test_no_opt_in_no_replay_and_role_boundaries(self):
        with patch.object(brain, "configured", return_value=True):
            self.queue("不会追溯这条旧消息。")
            self.assertEqual(self.worker.status()["pending"], 0)
        self.enable()
        self.queue("我的密码是非常私密的。")
        a = self.queue("每到冬天就会去海边捡贝壳。")
        b = self.queue("我答应下次陪你整理采集记录。", "assistant")
        c = self.queue("咱们给这个仪式起名叫冬日采集。")
        api = await self.analyze(self.item(a, "episode"), self.item(b, "self"), self.item(b, "fact"),
                                 self.item(c, "relationship"), self.item(a, "fact", evidence="我喜欢潜水。"))
        api.assert_awaited_once()
        self.assertNotIn("旧消息", str(api.await_args))
        self.assertNotIn("非常私密", api.await_args.args[0][1]["content"])
        self.assertEqual({m["kind"] for m in self.memory.list()}, {"self","relationship","episode"})
        self.assertTrue(all(m["origin"]=="model" and m["confidence"]==.93 for m in self.memory.list()))
        self.assertEqual(self.worker.status()["pending"], 0)

    async def test_late_model_cannot_restore_erased_memory(self):
        self.enable()
        original = self.queue("每次下雨都会跑去阳台收衣服。")
        gate, started = asyncio.Event(), asyncio.Event()

        async def delayed(*args):
            started.set()
            await gate.wait()
            return json.dumps([self.item(original, "episode")])

        with patch.object(brain, "complete", delayed):
            task = asyncio.create_task(self.worker.reflect())
            await asyncio.wait_for(started.wait(),5)
            self.studio.barrier()
            gate.set()
            await task
        self.assertFalse(self.memory.list(archived=True))
        self.assertFalse(self.worker.status()["pending"])

    async def test_restart_queue_scoped_to_provider(self):
        self.enable()
        with patch.dict("os.environ", AMADEUS_API_BASE="https://first.invalid"):
            self.queue("我在阳台养了一盆薄荷。")
        self.worker = MemoryWorker(Studio(self.studio.path))
        with patch.dict("os.environ", AMADEUS_API_BASE="https://second.invalid"):
            (await self.analyze()).assert_not_awaited()
        self.assertEqual(self.worker.status()["pending"], 0)

    async def test_failure_has_bounded_retries(self):
        self.enable()
        self.queue("又一次在实验室过夜了。")
        with patch.object(brain, "complete", side_effect=brain.BrainError("fake")) as api:
            for _ in range(3):
                with self.studio.db() as db:
                    db.execute("UPDATE analysis_queue SET retry_at=0")
                await self.worker.reflect()
                await self.worker.reflect()
            self.assertEqual(api.await_count,3)
        self.assertFalse(self.worker.status()["pending"])

    async def test_multiturn_merge_and_attribution(self):
        self.enable()
        earlier = self.queue("新的录音棚搬到了学校附近。")
        later = self.queue("花了三天才把隔音板装好。")
        await self.analyze(self.item(later, "episode",
                           context=[dict(source_id=earlier["id"], evidence=earlier["zh"])]))
        record, = self.memory.list()
        self.assertIn("录音棚",record["content"])
        self.assertIn("隔音板",record["content"])
        self.assertIn("#"+str(earlier["id"]),record["source_text"])

    async def test_preference_revision_reinforce_and_forget(self):
        self.enable()
        first = self.queue("以前每天早上都会喝咖啡。")
        await self.analyze(self.item(first, "preference"))
        old, = self.memory.list()
        later = self.queue("现在已经不喝咖啡了。")
        await self.analyze(self.item(later,"preference",action="replace",target_id=old["id"]))
        new, = self.memory.list()
        self.assertIn("不喝",new["content"])
        self.assertEqual(self.memory.list(archived=True)[1]["state"],"superseded")
        again = self.queue("最近还是不喝咖啡。")
        await self.analyze(self.item(again,"preference",action="reinforce",target_id=new["id"]))
        self.assertEqual(self.memory.list()[0]["reinforcements"],1)
        self.memory.delete(new["id"])
        self.assertEqual(self.memory.list(archived=True), [])

    async def test_follow_up_after_event_and_only_once(self):
        self.studio.put("prefs", {"proactive": True,"quiet_from":0,"quiet_to":0})
        data = self.studio.accept("明天下午要去面试，有点紧张。", "keyboard", defer_recall=True)
        row = data["changes"]["saved"][0]
        due = row["follow_at"]
        self.assertIsNotNone(due)
        self.assertIsNone(self.studio.next_topic(due-3600, 250))
        self.assertEqual(self.studio.next_topic(due+10, 250)["id"],row["id"])
        self.studio.mark_topic(row["id"], due+10)
        self.studio.put("last_user",due+100)
        self.assertIsNone(self.studio.next_topic(due+7300, 250))
        self.studio.accept("拿到 offer 了！","keyboard", defer_recall=True)
        self.assertEqual(self.memory.list("面试",archived=True)[0]["state"],"completed")
        self.assertEqual(self.memory.list("面试"),[])

    async def test_recall_reinforces_once_and_old_context_uses_live_sources(self):
        a = self.studio.accept("我喜欢喝绿茶。", "keyboard", defer_recall=True)
        self.studio.accept("我喜欢草莓。", "keyboard", defer_recall=True)
        for i in range(18):
            self.studio.log("user",f"第{i}轮")
        r = a["changes"]["saved"][0]
        with patch("core.learning.time.time",return_value=time.time()+70):
            learning.reinforce(self.memory,[r])
            learning.reinforce(self.memory,[r])
        self.assertEqual(self.memory.list("绿茶")[0]["reinforcements"],1)
        consolidation.rebuild(self.memory)
        self.assertEqual(len(consolidation.recent(self.memory)),1)
        self.assertIn("绿茶",str(consolidation.context(self.studio,[],self.studio.history(prompt=True))))
        self.memory.update(r["id"],"我喜欢茉莉花。",5)
        self.assertEqual(consolidation.recent(self.memory),[])
        self.assertNotIn("绿茶",str(consolidation.context(self.studio,[],self.studio.history(prompt=True))))
        self.studio.barrier()
        self.assertFalse(consolidation.context(self.studio,[],self.studio.history(prompt=True)))

    @unittest.skipUnless(embedding.status()["available"], "requires packaged Q8 model")
    async def test_semantic_recall_real_model_and_deletion(self):
        for i,text in enumerate(("上次熬到凌晨三点，终于把红莉栖的声音调对了。","我喜欢红茶。",
                                 "明天下午要去给导师演示 Amadeus，别又当场卡住就好。","我家的猫叫布丁。",
                                 "又把咖啡放凉了，一调模型就忘了时间。","咱俩第一次一起进实验室。")):
            self.memory.observe(text,i+1,"old")
        self.studio.new_session()
        await self.worker.maintain()
        self.assertEqual(self.worker.status()["indexed"],6)
        self.assertTrue(self.worker.status()["summaries"])
        memory = Studio(self.studio.path).memory
        first = await asyncio.to_thread(memory.recall,"那次通宵解决了哪个问题？")
        self.assertIn("凌晨三点",first[0]["content"])
        pet = await asyncio.to_thread(memory.recall,"うちのペットの名前は？")
        self.assertIn("布丁",pet[0]["content"])
        memory.delete(first[0]["id"])
        self.assertEqual(self.worker.status()["indexed"],5)
        self.assertNotIn("凌晨三点",str(self.worker.status()["summaries"]))
        self.studio.erase()
        with self.studio.db() as db:
            for table in ("analysis_queue","memories","memory_vectors","memory_terms","digests","digest_members"):
                self.assertFalse(db.execute("SELECT * FROM "+table).fetchall())
