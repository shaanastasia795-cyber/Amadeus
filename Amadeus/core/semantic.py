"""Local dense index. The database owns all links, never the model cache."""

from __future__ import annotations

import re
import threading

import numpy as np

DIM = 1024
_index_lock = threading.Lock()


def initialize(db):
    # Upgrade an existing user database in place. No raw transcript is replayed.
    columns = {r[1] for r in db.execute("PRAGMA table_info(memories)")}
    for col, spec in {
        "origin": "TEXT NOT NULL DEFAULT 'manual'",
        "state": "TEXT NOT NULL DEFAULT 'active'",
        "confidence": "REAL NOT NULL DEFAULT 1",
        "reinforcements": "INTEGER NOT NULL DEFAULT 0",
        "last_recalled": "REAL NOT NULL DEFAULT 0",
        "follow_at": "REAL",
        "replaced_by": "INTEGER REFERENCES memories(id) ON DELETE CASCADE",
    }.items():
        if col not in columns:
            db.execute(f"ALTER TABLE memories ADD COLUMN {col} {spec}")
    if "origin" not in columns:
        db.execute("UPDATE memories SET origin='rule' WHERE source_id IS NOT NULL")
    db.execute("""UPDATE memories SET fingerprint='@self|' || fingerprint
                  WHERE kind='self' AND substr(fingerprint,1,6)<>'@self|'""")
    db.executescript("""
        CREATE INDEX IF NOT EXISTS memories_by_state ON memories(state,updated_at DESC,id DESC);
        CREATE INDEX IF NOT EXISTS memories_for_indexing ON memories(state,id DESC);
        CREATE INDEX IF NOT EXISTS memories_archive ON memories(updated_at DESC,id DESC) WHERE state<>'active';
        CREATE INDEX IF NOT EXISTS memories_by_session ON memories(session_id,source_id) WHERE state='active';
        CREATE INDEX IF NOT EXISTS memories_by_source ON memories(source_id) WHERE source_id IS NOT NULL;
        CREATE INDEX IF NOT EXISTS memories_by_replacement ON memories(replaced_by) WHERE replaced_by IS NOT NULL;
        CREATE TABLE IF NOT EXISTS memory_evidence(
            memory_id INTEGER REFERENCES memories(id) ON DELETE CASCADE,
            source_id INTEGER NOT NULL, quote TEXT NOT NULL,
            PRIMARY KEY(memory_id,source_id));
        CREATE INDEX IF NOT EXISTS evidence_by_source ON memory_evidence(source_id);
        CREATE TABLE IF NOT EXISTS memory_vectors(
            memory_id INTEGER PRIMARY KEY REFERENCES memories(id) ON DELETE CASCADE,
            model TEXT NOT NULL, embedding BLOB NOT NULL);
        CREATE INDEX IF NOT EXISTS vectors_by_model ON memory_vectors(model);
        CREATE TABLE IF NOT EXISTS digests(
            id INTEGER PRIMARY KEY, content TEXT NOT NULL, updated_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS digest_members(
            digest_id INTEGER REFERENCES digests(id) ON DELETE CASCADE,
            memory_id INTEGER REFERENCES memories(id) ON DELETE CASCADE,
            PRIMARY KEY(memory_id,digest_id));
        CREATE TRIGGER IF NOT EXISTS memory_rewritten AFTER UPDATE OF content,state ON memories
        WHEN new.content<>old.content OR new.state<>old.state BEGIN
            DELETE FROM memory_vectors WHERE memory_id=old.id;
            DELETE FROM digests WHERE id IN (SELECT digest_id FROM digest_members WHERE memory_id=old.id);
        END;
        CREATE TRIGGER IF NOT EXISTS memory_erased BEFORE DELETE ON memories BEGIN
            DELETE FROM digests WHERE id IN (SELECT digest_id FROM digest_members WHERE memory_id=old.id);
        END;
    """)


def status():
    try:
        from . import embedding
        return embedding.status()
    except (ImportError, OSError):
        return {"available": False, "model": "Qwen3-Embedding-0.6B Q8_0"}


def counts(memory):
    info = status()
    with memory._connection() as db:
        # Use the covering index for progress checks, without reading 4 KiB
        # vector pages on the UI thread or sorting the next indexing batch.
        total, indexed = db.execute("""
            SELECT count(*), count(v.memory_id)
            FROM memories m LEFT JOIN memory_vectors v INDEXED BY vectors_by_model
              ON v.memory_id=m.id AND v.model=?
            WHERE m.state='active'""", (info["model"],)).fetchone()
    return dict(info, total=total, indexed=indexed)


def index(memory, limit=8):
    """A bounded chunk per pass. Never hold a write transaction during inference."""
    info = status()
    if not info["available"]:
        return 0
    from . import embedding
    with _index_lock:
        with memory._connection() as db:
            rows = db.execute("""SELECT m.id,m.content FROM memories m
                LEFT JOIN memory_vectors v INDEXED BY vectors_by_model ON m.id=v.memory_id AND v.model=?
                WHERE m.state='active' AND v.memory_id IS NULL ORDER BY m.id DESC LIMIT ?""",
                              (info["model"], limit)).fetchall()
        if not rows:
            return 0
        values = embedding.encode([r["content"].rstrip("。") + "。" for r in rows])
        if values.shape != (len(rows), DIM) or not np.isfinite(values).all():
            raise ValueError("向量输出无效")
        # A concurrent edit, forget or clear may have happened during inference.
        with memory._connection(write=True) as db:
            db.executemany("""INSERT OR REPLACE INTO memory_vectors
                SELECT id,?,? FROM memories WHERE id=? AND content=? AND state='active'""",
                           ((info["model"], v.astype("<f4", copy=False).tobytes(), r["id"], r["content"])
                            for r, v in zip(rows, values)))
        return len(rows)


def nearest(memory, text):
    """Exact cosine on normalized vectors, in small blocks, on a worker thread."""
    info = counts(memory)
    if not info["available"] or not info["total"]:
        return {}
    from . import embedding
    if info["indexed"] < info["total"]:
        index(memory, 12)
    query = embedding.encode([text[:512]], query=True)[0]
    leaders = []
    with memory._connection() as db:
        cursor = db.execute("SELECT memory_id,embedding FROM memory_vectors WHERE model=? AND length(embedding)=?",
                            (info["model"], DIM * 4))
        while rows := cursor.fetchmany(512):
            matrix = np.frombuffer(b"".join(r[1] for r in rows), dtype="<f4").reshape(-1, DIM)
            scores = np.einsum("ij,j->i", matrix, query)
            # Only each block's best 32 can be in the global top 32. Preserve
            # database order for tied scores, including across block boundaries.
            leaders.extend((float(scores[i]), rows[i][0])
                           for i in np.argsort(-scores, kind="stable")[:32] if np.isfinite(scores[i]))
            leaders.sort(key=lambda pair: -pair[0])
            del leaders[32:]
        best = {ident: score for score, ident in leaders if score >= .40}
        # When languages differ, accept a weaker match only if there is a
        # clear margin over alternatives. A lone low score is insufficient.
        if not best and len(leaders) >= 2:
            score, ident = leaders[0]
            if score >= .33 and score - leaders[1][0] >= .07:
                row = db.execute("SELECT content FROM memories WHERE id=?", (ident,)).fetchone()
                if row and bool(re.search("[ぁ-ヿ]", row[0])) != bool(re.search("[ぁ-ヿ]", text)):
                    best[ident] = score
    return best
