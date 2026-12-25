"""Rebuildable, local extractive digests. Never summarize the raw chat log."""

from collections import defaultdict
from datetime import datetime

import numpy as np

from . import semantic
from .memory import _SECRET

_GROUPS = {
    "fact": "个人资料", "preference": "长期偏好", "goal": "计划与进度",
    "episode": "近期经历", "emotion": "当时的心情", "relationship": "共同经历",
    "self": "角色自己的观点与承诺", "related": "相关经历",
}


def _related(db, rows):
    """Connect earlier events to related plans, without changing source facts."""
    if len(rows) < 2:
        return
    ids = {r["id"]: r for r in rows[:160]}
    slots = ",".join("?" for _ in ids)
    pairs = db.execute(f"""SELECT memory_id,embedding FROM memory_vectors
        WHERE memory_id IN ({slots}) AND model=? AND length(embedding)=?""",
                       (*ids, semantic.status()["model"], 4*semantic.DIM)).fetchall()
    if len(pairs) < 2:
        return
    data = np.frombuffer(b"".join(r[1] for r in pairs), dtype="<f4").reshape(len(pairs),-1)
    used = set()
    for i in reversed(range(len(pairs))):
        if i in used:
            continue
        sim = np.einsum("ij,j->i", data, data[i])
        matches = [j for j in sim.argsort()[::-1] if j != i and j not in used and sim[j] >= .60][:3]
        if matches:
            used.update([i,*matches])
            yield [ids[pairs[j][0]] for j in [i,*matches]]


def rebuild(memory):
    # Snapshot and cluster without reserving the writer for NumPy or formatting.
    pending = []
    with memory._connection() as db:
        rows = db.execute("""SELECT id,content,kind,created_at,updated_at,importance,reinforcements
            FROM memories WHERE state='active'
            ORDER BY updated_at DESC,id DESC LIMIT 1000""").fetchall()
        groups, events = defaultdict(list), []
        for row in rows:
            if _SECRET.search(row["content"]):
                continue
            kind = row["kind"]
            if kind in ("episode","goal"):
                events.append(row)
            month = datetime.fromtimestamp(row["created_at"]).strftime("%Y-%m")
            groups[(kind, month if kind in ("episode", "emotion") else "")].append(row)
        for number, linked in enumerate(_related(db, events)):
            groups[("related", number)] = linked
        for (kind, _), group in groups.items():
            # Preferences/identity and role opinions are always kept separate.
            if len(group) < 2:
                continue
            if kind == "related":
                group.sort(key=lambda r: r["created_at"])
            else:
                group.sort(key=lambda r: (r["importance"], min(r["reinforcements"], 4), r["updated_at"]),
                           reverse=True)
            sources = []
            content = _GROUPS[kind] + "　"
            for row in group[:6]:
                stamp = datetime.fromtimestamp(row["created_at"]).strftime("%Y-%m-%d")
                part = f"〔{stamp}〕{row['content']}"
                if len(content) + len(part) > 490:
                    continue
                content += part + "。"
                sources.append(row)
            if len(sources) < 2:
                continue
            pending.append((content, max(r["updated_at"] for r in sources), sources))

    ids = {r["id"] for _, _, sources in pending for r in sources}
    slots = ",".join("?" for _ in ids)
    with memory._connection(write=True) as db:
        # Revalidate under BEGIN IMMEDIATE. Once committed, the rewrite and
        # erase triggers revoke the entire digest on any later member change.
        live = dict(db.execute(f"""SELECT id,content FROM memories
            WHERE state='active' AND id IN ({slots})""", tuple(ids))) if ids else {}
        db.execute("DELETE FROM digests")
        for content, updated_at, sources in pending:
            if any(live.get(r["id"]) != r["content"] for r in sources):
                continue
            key = db.execute("INSERT INTO digests(content,updated_at) VALUES(?,?)",
                             (content, updated_at)).lastrowid
            db.executemany("INSERT INTO digest_members VALUES(?,?)", ((key, r["id"]) for r in sources))


def recent(memory):
    with memory._connection() as db:
        return [dict(r) for r in db.execute("SELECT * FROM digests ORDER BY updated_at DESC LIMIT 8")]


def context(studio, recalled, history):
    """One related digest and one rolling synopsis of earlier turns, at most."""
    if not studio.prefs()["use_memory"]:
        return []
    result = []
    ids = [m["id"] for m in recalled[:3] if m.get("slot") != "name"]
    with studio.db() as db:
        if ids:
            places = ",".join("?" for _ in ids)
            best = db.execute(f"""SELECT d.* FROM digests d JOIN digest_members m ON d.id=m.digest_id
                WHERE m.memory_id IN ({places}) GROUP BY d.id
                HAVING count(*)>=2 OR d.content LIKE '相关经历%'
                ORDER BY d.content LIKE '相关经历%' DESC,count(*) DESC,d.updated_at DESC LIMIT 1""",
                              tuple(ids)).fetchone()
            if best:
                result.append(dict(best, kind="summary"))
        if history:
            previous = db.execute("""SELECT content,kind,updated_at FROM memories
                WHERE session_id=? AND source_id>? AND source_id<? AND state='active'
                ORDER BY source_id DESC LIMIT 8""", (studio.get("session", db=db),
                studio.get("cutoff", 0, db), history[0]["id"])).fetchall()
            seen = {m["content"] for m in recalled}
            lines = [f"{_GROUPS[r['kind']]}·{r['content']}" for r in reversed(previous)
                     if r["content"] not in seen and not _SECRET.search(r["content"])]
            if lines:
                result.append(dict(kind="summary", content="本次通话早些时候　" + "。".join(lines)[-450:],
                                   updated_at=previous[0]["updated_at"]))
    return result
