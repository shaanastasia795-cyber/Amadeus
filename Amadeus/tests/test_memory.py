import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from core.memory import Memory, erase_request


class MemoryTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = str(Path(tmp.name) / "研究所" / "test.sqlite")
        self.memory = Memory(self.path)

    def observe(self, text, i=1):
        return self.memory.observe(text, source_id=i, session_id="call-α")

    def test_reopen_and_trace_only_the_relevant_clause(self):
        first = self.observe("我叫小明，喜欢喝咖啡，我住在青岛。", 17)
        self.assertEqual(len(first["saved"]), 3)
        db = Memory(self.path)
        row = db.recall("你记得我叫什么名字吗？", limit=1)[0]
        self.assertEqual(row["slot"], "name")
        self.assertEqual(row["content"], "我叫小明")
        self.assertEqual(row["source_id"], 17)
        self.assertEqual(row["session_id"], "call-α")
        self.assertEqual(row["source_text"], "我叫小明")
        self.assertEqual(db.recall("我在哪个城市生活？")[0]["slot"], "location")
        self.assertEqual(db.recall("我爱喝什么？")[0]["kind"], "preference")

    def test_questions_fiction_and_secrets_are_not_facts(self):
        for s in (
            "你记得我喜欢喝什么吗？", "我喜欢喝什么", "我叫什么", "我在做什么",
            "假如有一天，我喜欢上了数学。", "比如，我叫蓝莓。",
            "她说：“我叫阿薇，我住在杭州。”", "助手：我叫小明。", "他喜欢咖啡。",
            "她说她住在杭州，喜欢咖啡。", "我的同事叫小王，喜欢看书。",
            "我可能喜欢喝咖啡", "不要记住：我喜欢咖啡。", "记住，密码是露珠。",
            "记住：API_KEY=foo", "请记住我的手机号是 13800138000。",
            "提醒我明天八点去上班", "明天会下雨吗？", "我叫你别记这些。",
        ):
            with self.subTest(text=s):
                self.assertEqual(self.observe(s)["saved"], [])
        self.assertEqual(self.memory.list(), [])

    def test_elliptical_profile_and_object_first_forgetting(self):
        self.observe("我叫阿辰，生日是11月8日，住在上海。")
        self.assertEqual(self.memory.recall("我的生日？")[0]["slot"], "birthday")
        self.assertEqual(self.memory.recall("我住哪？")[0]["slot"], "location")
        self.observe("我有一只叫布丁的小猫。")
        self.assertIn("布丁", self.memory.recall("我家宠物叫什么名字？")[0]["content"])
        self.assertEqual(self.observe("把我的名字忘掉吧。")["removed"][0]["slot"], "name")
        self.assertFalse(self.memory.list("阿辰"))

    def test_correction_replaces_identity_but_keeps_other_slots(self):
        old = self.observe("请叫我晓曦，我住在苏州。")["saved"]
        self.assertEqual(self.observe("我叫晓曦。")["saved"], [])
        correction = self.observe("以后就叫我暮色吧。", 2)
        self.assertEqual(correction["removed"], old[:1])
        self.assertEqual(correction["saved"][0]["content"], "我叫暮色")
        self.assertFalse(self.memory.list("晓曦"))
        self.assertEqual(len(self.memory.list()), 2)
        self.assertEqual(self.observe("我现在搬到成都了。")["removed"][0]["slot"], "location")
        self.assertFalse(self.memory.list("苏州"))

    def test_corrections_inside_one_utterance_report_only_current_content(self):
        result = self.observe("我叫Alice，不对，我叫Bob。")
        self.assertEqual(result["removed"], [])
        self.assertEqual([r["content"] for r in result["saved"]], ["我叫Bob"])

    def test_preferences_change_independently(self):
        self.observe("我喜欢喝咖啡，我喜欢红茶，我最喜欢的颜色是蓝色。")
        self.observe("我最喜欢的颜色是绿色。")
        change = self.observe("我现在不喜欢咖啡了。")
        self.assertEqual(change["removed"][0]["content"], "我喜欢喝咖啡")
        self.assertEqual(self.memory.recall("我最喜欢什么颜色")[0]["content"], "我最喜欢的颜色是绿色")
        self.assertEqual(len(self.memory.list("红茶")), 1)
        self.assertEqual(len(self.memory.list("咖啡")), 1)
        self.assertFalse(self.memory.list("蓝色"))
        self.observe("我最喜欢的饮料是红茶。")
        self.observe("我不喜欢红茶了。")
        self.assertEqual([r["content"] for r in self.memory.list("红茶")], ["我不喜欢红茶了"])

    def test_multiple_kinds_and_synonym_search(self):
        self.observe("我最近在准备考试，压力有点大。")
        self.observe("我打算学画画。")
        self.observe("请记住：实验代号是Echo-300。")
        self.assertEqual(self.memory.recall("复习得怎么样？")[0]["kind"], "episode")
        self.assertEqual(self.memory.recall("最近有点焦虑。")[0]["kind"], "emotion")
        self.assertEqual(self.memory.recall("我有什么目标？")[0]["kind"], "goal")
        self.assertEqual(self.memory.recall("echo-300")[0]["content"], "实验代号是Echo-300")
        self.assertEqual(self.memory.recall("你好"), [])
        self.assertEqual(self.memory.recall("", 0), [])
        self.assertEqual(len(self.memory.recall("", 2)), 2)
        self.assertEqual(len(self.memory.recall("你还记得什么？")), 4)

    def test_targeted_forgetting_and_false_positives(self):
        self.observe("我叫小明，喜欢咖啡，喜欢红茶。")
        for query in ("忘记我的名字了吗？", "你忘掉我喜欢咖啡了吗？", "如果忘掉咖啡会怎样？",
                      "忘记全部记忆。", "删除。", "忘掉所有。", "忘掉所有记忆。"):
            self.assertFalse(self.observe(query)["removed"])
        self.assertEqual(len(self.memory.list()), 3)
        self.assertEqual(self.observe("请忘掉我的名字。")["removed"][0]["slot"], "name")
        removed = self.observe("请删除关于咖啡的记忆。")["removed"]
        self.assertEqual([r["content"] for r in removed], ["我喜欢咖啡"])
        self.assertEqual(self.memory.recall("咖啡"), [])
        self.assertNotIn("咖啡", str(self.memory.list()))
        self.assertEqual(self.memory.list()[0]["content"], "我喜欢红茶")
        self.observe("我喜欢喝咖啡。")
        self.assertEqual(self.observe("忘记我喜欢咖啡这件事。")["removed"][0]["content"], "我喜欢喝咖啡")
        self.assertEqual(self.memory.list()[0]["content"], "我喜欢红茶")

    def test_source_of_a_priority_change_and_rewrite(self):
        row = self.observe("我叫小白。")["saved"][0]
        change = self.memory.update(row["id"], row["content"], 2)
        self.assertEqual(change["source_id"], row["source_id"])
        change = self.memory.update(row["id"], "我叫小黑", 3)
        self.assertIsNone(change["source_id"])
        self.assertIsNone(change["source_text"])
        self.assertEqual(change["slot"], "name")
        self.assertEqual(change["created_at"], row["created_at"])
        self.assertEqual(self.memory.delete(row["id"]), change)
        self.assertFalse(self.memory.recall("小黑"))
        with self.assertRaises(KeyError):
            self.memory.delete(row["id"])

    def test_explicit_erasure_with_recording_disabled(self):
        self.observe("我叫小白")
        query = "请忘记我的名字，我喜欢喝咖啡。"
        self.assertTrue(erase_request(query))
        self.assertTrue(erase_request("把我的名字忘掉吧"))
        self.assertFalse(erase_request("你忘了我叫什么吗？"))
        self.assertFalse(erase_request("别忘了十分钟后提醒我喝水"))
        self.assertFalse(erase_request("如果要删除我的名字"))
        changes = self.memory.observe(query, 2, "test", erase_only=True)
        self.assertFalse(changes["saved"])
        self.assertEqual(changes["removed"][0]["slot"], "name")
        self.assertFalse(self.memory.list())

    def test_manual_memory_and_atomic_index(self):
        # A collision within the same speaker must still roll back the edit.
        # The opposite-speaker case is covered in test_lifelong.
        self.memory.add("下次问问实验数据", "self", 4)
        old = self.memory.add("数据浓度 90%_α", "self")
        self.assertEqual(self.memory.list("%_"), [old])
        with self.assertRaises(ValueError):
            self.memory.update(old["id"], "下次问问实验数据", 4)
        self.assertEqual(self.memory.recall("浓度")[0], old)
        self.memory.clear()
        self.assertEqual(Memory(self.path).list(), [])
        db = sqlite3.connect(self.path)
        self.addCleanup(db.close)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM memory_terms").fetchone()[0], 0)

    def test_manual_validation(self):
        for content, kind, level in [("", "self", 3), (" "*5, "fact", 3), ("a"*501, "fact", 3),
                                     ("A", "unknown", 3), ("A", "fact", 6), ("A", "fact", 0),
                                     ("A", "fact", True), ("A", "fact", 1.2)]:
            with self.subTest(content=content, kind=kind, importance=level):
                with self.assertRaises(ValueError):
                    self.memory.add(content, kind, level)
        self.assertFalse(self.memory.list())

    def test_importance_decay_and_persistence(self):
        with patch("core.memory.time.time", return_value=1_000_000):
            self.memory.add("课题 A", "fact", 5)
            self.memory.add("情绪 A", "emotion", 3)
        with patch("core.memory.time.time", return_value=1_300_000):
            self.memory.add("课题 B", "fact", 2)
            self.memory.add("情绪 B", "emotion", 3)
            self.assertEqual(self.memory.recall("课题")[0]["content"], "课题 A")
            self.assertEqual(self.memory.recall("情绪")[0]["content"], "情绪 B")
            self.assertEqual(len(self.memory.list()), 4)

    def test_concurrent_updates_do_not_create_dangling_terms(self):
        with ThreadPoolExecutor(max_workers=5) as pool:
            list(pool.map(lambda i: self.observe(f"我叫晓曦{i}。", i), range(20)))
        self.assertEqual(len(self.memory.list()), 1)
        db = sqlite3.connect(self.path)
        self.addCleanup(db.close)
        self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])


if __name__ == "__main__":
    unittest.main()
