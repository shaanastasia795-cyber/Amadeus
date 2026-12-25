"""Offline tests against the actual multilingual quantized model."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from core import embedding


class EmbeddingAvailabilityTest(unittest.TestCase):
    def test_missing_assets_and_empty_batch_need_no_model(self):
        with TemporaryDirectory() as tmp, patch.object(embedding, "HOME", Path(tmp)), \
                patch.object(embedding, "_engine", None):
            self.assertFalse(embedding.status()["available"])
            self.assertEqual(embedding.encode([]).shape, (0, 1024))
            with self.assertRaises(RuntimeError):
                embedding.encode(["我的名字？"], query=True)
            with self.assertRaises(TypeError):
                embedding.encode(["明天", None])

    def test_foreign_abi_fails_before_native_load(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "llama.dll").write_bytes(b"wrong build")
            with self.assertRaises(RuntimeError):
                embedding.verify(folder)


@unittest.skipUnless(embedding.status()["available"], "run desktop/embedding_assets.py first")
class EmbeddingRetrievalTest(unittest.TestCase):
    def rank(self, docs, queries, expected):
        documents = embedding.encode(docs)
        questions = embedding.encode(queries, query=True)
        for matrix, size in ((documents, len(docs)), (questions, len(queries))):
            self.assertEqual(matrix.shape, (size, 1024))
            self.assertEqual(matrix.dtype, np.float32)
            np.testing.assert_allclose(np.linalg.norm(matrix, axis=1), 1, atol=1e-5)
        scores = questions @ documents.T
        self.assertEqual(scores.argmax(axis=1).tolist(), expected, scores)

    def test_japanese_queries_find_chinese_facts_and_preferences(self):
        self.rank(
            ["我喜欢周末去海边摄影。", "我在准备下个月的研究生入学考试。", "我养了一只名叫雪团的猫。",
             "我对花生过敏，不能食用。", "明晚我要去看医生。"],
            ["我最近在为哪场测试复习？", "私のペットの名前は？", "どの食べ物がアレルギーの原因ですか？",
             "我平时有什么爱好？"],
            [1, 2, 3, 0],
        )

    def test_chinese_queries_find_japanese_events(self):
        self.rank(
            ["海で写真を撮るのが好きです。", "東京の医学部を目指して受験勉強をしています。",
             "うちにはプリンという猫がいます。", "ピーナッツを食べるとアレルギー症状が出ます。",
             "明日の朝、病院の予約があります。"],
            ["我最近在为哪场测试复习？", "我养的宠物叫什么？", "我在饮食方面需要避开什么？",
             "平时我喜欢用相机拍啥？"],
            [1, 2, 3, 0],
        )

    def test_calls_from_worker_threads_and_batch_boundaries(self):
        items = ["我养了一只猫。", "明天要考试。", "今日は晴れですね。"]
        with ThreadPoolExecutor(max_workers=3) as pool:
            individual = np.vstack(list(pool.map(lambda t: embedding.encode([t]), items)))
        batch = embedding.encode(items * 6)
        self.assertEqual(batch.shape, (18, 1024))
        self.assertEqual((batch @ individual.T).argmax(axis=1).tolist(), [0, 1, 2] * 6)
        # Quantized kernels may round inputs differently in a larger batch.
        self.assertTrue(np.all((batch * np.tile(individual, (6, 1))).sum(1) > .98))
