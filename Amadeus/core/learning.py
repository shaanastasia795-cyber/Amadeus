"""Commit evidence-backed model suggestions, with no model access to SQL."""

from __future__ import annotations

import time

from . import events
from .memory import _Item, _key, _fingerprint, _classify, _SECRET, KINDS, contains_profile


def reinforce(memory, rows):
    """Recall counts once per hour per item, and only after a completed reply."""
    now = time.time()
    with memory._connection(write=True) as db:
        db.executemany("""UPDATE memories SET reinforcements=reinforcements+1,last_recalled=?
            WHERE id=? AND state='active' AND last_recalled<? AND updated_at<?""",
                       ((now, r["id"], now - 3600, now - 60) for r in rows[:2]
                        if r["kind"] != "summary" and r.get("slot") != "name"))


def _apply_one(memory, db, suggestion, source, known):
    text = suggestion["content"].strip()
    kind = suggestion["kind"]
    action = suggestion["action"]
    evidence = suggestion["evidence"]
    confidence = suggestion["confidence"]
    if (kind not in KINDS or (kind == "self") != (source["role"] == "assistant")
            or not 0.72 <= confidence <= 1 or not evidence or evidence not in source["zh"]
            or not _key(text) or _SECRET.search(text) or _SECRET.search(source["zh"])):
        return
    if kind not in ("fact","preference","self") and contains_profile(text):
        return
    importance = suggestion["importance"]
    memory._validate(text, kind, importance)
    when = suggestion.get("follow_at")
    if (kind not in ("episode", "goal", "relationship","self") or not when or events.resolved_topic(text)
            or not time.time() < when < time.time()+366*86400):
        when = None
    # A later edit may have replaced the proposed target. Never guess a new ID.
    target = None
    if action in ("reinforce", "complete", "replace"):
        ident = suggestion["target_id"]
        if ident not in known:
            return
        target = db.execute("SELECT * FROM memories WHERE id=? AND state='active'", (ident,)).fetchone()
        if (not target or target["content"] != known[ident]["content"]
                or (target["kind"] == "self") != (kind == "self")
                or (target["source_id"] or 0) > source["id"]):
            return
        if action == "complete" and target["kind"] != "goal" and not target["follow_at"]:
            return
        if action == "replace" and (confidence < .85 or target["kind"] != kind):
            return
    elif action != "add":
        return

    duplicate = db.execute("SELECT * FROM memories WHERE fingerprint=?", (_fingerprint(text,kind),)).fetchone()
    if duplicate and duplicate["state"] != "active":
        return
    if action == "reinforce":
        duplicate = target
    sources = suggestion.get("evidence_sources", [])
    if not duplicate and len(sources) <= 1:
        # Avoid a second near-identical copy of the same statement from the
        # immediate offline pass. Never merge distinct people solely by cosine.
        for row in db.execute("SELECT * FROM memories WHERE source_id=? AND state='active' AND kind=?",
                              (source["id"], kind)):
            a, b = row["fingerprint"], _key(text)
            if (a in b or b in a) and min(len(a),len(b)) >= .70*max(len(a),len(b)):
                duplicate = row
                break

    if target and action in ("complete", "replace") and (not duplicate or target["id"] != duplicate["id"]):
        state = "completed" if action == "complete" else "superseded"
        db.execute("UPDATE memories SET state=?,slot=NULL,follow_at=NULL WHERE id=?", (state, target["id"]))
    if duplicate:
        if duplicate["kind"] != kind and action != "reinforce":
            raise ValueError("同一原文已归为其他类别")
        new_id = duplicate["id"]
        if duplicate["source_id"] == source["id"] and duplicate["origin"] == "rule":
            db.execute("""UPDATE memories SET follow_at=coalesce(?,follow_at),confidence=?,
                importance=max(importance,?) WHERE id=?""", (when, confidence, importance, new_id))
        elif duplicate["source_id"] != source["id"] and duplicate["last_recalled"] < source["created_at"]:
            db.execute("""UPDATE memories SET reinforcements=reinforcements+1,last_recalled=?,
                          follow_at=coalesce(?,follow_at) WHERE id=?""", (time.time(), when, new_id))
    else:
        parsed = _classify(text.rstrip("。！!")) if kind != "self" else None
        slot = parsed.slot if parsed and parsed.kind == kind else None
        trace = "\n".join(f"#{x['source_id']} {x['evidence']}" for x in sources) if sources else evidence
        item = _Item(text, kind, importance, slot)
        saved = memory._save(db, item, source["id"], trace, source["session"])
        new_id = saved["id"]
        if action != "complete":
            when = when or events.follow_time(text, source["created_at"])
        else:
            when = None
        db.execute("""UPDATE memories SET origin='model',confidence=?,follow_at=?,created_at=?,
                      updated_at=? WHERE id=?""", (confidence, when, source["created_at"],source["created_at"],new_id))
        for part in sources:
            ident, quote = part["source_id"], _key(part["evidence"])
            db.execute("INSERT INTO memory_evidence VALUES(?,?,?)", (new_id,ident,quote))
            # A multi-turn account replaces its verbatim offline fragments.
            # A different clause, manual edit or identity field remains intact.
            if len(sources) > 1:
                db.execute("""DELETE FROM memories WHERE origin='rule' AND source_id=? AND kind=?
                  AND state='active' AND slot IS NULL AND fingerprint=?""", (ident,kind,quote))
    if action == "replace" and target["id"] != new_id:
        db.execute("UPDATE memories SET replaced_by=? WHERE id=?", (new_id,target["id"]))


def commit(memory, messages, known, suggestions):
    """Check the queue inside the write transaction so forget wins over late analysis."""
    by_id = {m["id"]: m for m in messages}
    refs = {m["id"]: m for m in known}
    with memory._connection(write=True) as db:
        if not by_id or not all(db.execute("SELECT 1 FROM analysis_queue WHERE message_id=?", (i,)).fetchone()
                                for i in by_id):
            return False
        for entry in suggestions:
            db.execute("SAVEPOINT proposed")
            try:
                _apply_one(memory, db, entry, by_id[entry["source_id"]], refs)
            except (KeyError, TypeError, ValueError):
                db.execute("ROLLBACK TO proposed")
            db.execute("RELEASE proposed")
        db.executemany("DELETE FROM analysis_queue WHERE message_id=?", ((i,) for i in by_id))
    return True
