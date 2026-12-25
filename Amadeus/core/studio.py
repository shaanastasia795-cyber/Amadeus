"""Single-user local call state, relationship and scheduler."""
from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from .memory import Memory, erase_request
from . import topics
from .events import follow_time
from .reminders import parse_reminder
from .voice_style import MOODS
from .affect import BASELINE, adjust, after_reply
from .performance import plan

STYLE_DEFAULTS = dict(reply_length="auto", banter="auto", questions="auto")
DEFAULTS = dict(auto_memory=True, reflect=False, proactive=False, quiet_from=23, quiet_to=8,
                cooldown=60, idle=120, use_memory=True, topic_mode="mixed", daily_limit=3,
                background=False, continuity=False, **STYLE_DEFAULTS)


def quiet(prefs, now):
    a, b = prefs["quiet_from"], prefs["quiet_to"]
    hour = datetime.fromtimestamp(now).hour
    return (a <= hour < b) if a <= b else hour >= a or hour < b


class Studio:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.memory = Memory(str(path))
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS app_state (k TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT NOT NULL,
                    role TEXT NOT NULL, zh TEXT NOT NULL, ja TEXT NOT NULL, emotion TEXT NOT NULL,
                    origin TEXT NOT NULL, created_at REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS by_session ON messages(session,id);
                CREATE INDEX IF NOT EXISTS proactive_times ON messages(created_at) WHERE origin='proactive';
                CREATE INDEX IF NOT EXISTS openings ON messages(session,id) WHERE origin IN ('invited','proactive');
                CREATE TABLE IF NOT EXISTS message_playback (
                    message_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
                    cues TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS reminders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, due REAL NOT NULL,
                    fired REAL, created_at REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS pending_reminders ON reminders(due) WHERE fired IS NULL;
                CREATE TABLE IF NOT EXISTS followups (memory_id INTEGER PRIMARY KEY, sent REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS analysis_queue(
                    message_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
                    provider TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, retry_at REAL NOT NULL DEFAULT 0);
                CREATE TRIGGER IF NOT EXISTS topic_erased AFTER DELETE ON memories BEGIN
                    DELETE FROM followups WHERE memory_id=old.id;
                END;
            """)
            if not self.get("session", None, db):
                self.put("session", uuid.uuid4().hex, db)
            db.execute("DELETE FROM app_state WHERE k IN ('recent_topics','last_was_memory')")
        self.generation = 0
        self.contact_revision = 0

    def db(self):
        # Both stores share the file and its WAL and foreign-key settings.
        return self.memory._connection(timeout=5)

    def get(self, key, default=None, db=None):
        if db is None:
            with self.db() as conn:
                return self.get(key, default, conn)
        r = db.execute("SELECT value FROM app_state WHERE k=?", (key,)).fetchone()
        return json.loads(r[0]) if r else default

    def put(self, key, value, db=None):
        if db is None:
            with self.db() as conn:
                return self.put(key, value, conn)
        db.execute("INSERT OR REPLACE INTO app_state VALUES (?,?)",
                   (key, json.dumps(value, ensure_ascii=False)))

    def prefs(self, db=None):
        saved = self.get("prefs", {}, db)
        # Existing opt-ins covered memory follow-ups only.
        if saved.get("proactive") and "topic_mode" not in saved:
            saved["topic_mode"] = "memory"
        return DEFAULTS | saved

    def affect(self, now=None):
        return adjust(self.get("affect", BASELINE), time.time() if now is None else now)

    def dialogue_state(self):
        prefs = self.prefs()
        return self.affect() | {key: prefs[key] for key in STYLE_DEFAULTS}

    def barrier(self):
        # Old source messages and old assistant restatements can remain visible
        # in the transcript, but neither can re-enter a prompt after forgetting.
        self.generation += 1
        with self.db() as db:
            db.execute("DELETE FROM analysis_queue")
            self.put("cutoff", db.execute("SELECT coalesce(max(id),0) FROM messages").fetchone()[0], db)

    def new_session(self, *, resume=None, expected=None):
        # Keep familiarity and trust across calls, release the previous scene.
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            current = self.get("session", db=db)
            if expected is not None and expected != current:
                raise ValueError("当前对话已切换，请重新打开会话记录。")
            if resume is not None:
                if resume == current:
                    return
                if not db.execute("SELECT 1 FROM messages WHERE session=? LIMIT 1", (resume,)).fetchone():
                    raise KeyError(resume)
            state = adjust(self.get("affect", BASELINE, db), time.time())
            self.put("session", resume or uuid.uuid4().hex, db)
            self.put("affect", dict(state, mood="neutral", intensity=0., irritation=0.), db)
        self.generation += 1

    def erase(self):
        self.generation += 1
        prefs = self.prefs() | dict(STYLE_DEFAULTS, reflect=False, proactive=False,
                                    background=False, continuity=False)
        self.memory.clear()
        with self.db() as db:
            # Keep the non-secret endpoint fingerprint so a later switch via
            # the environment still fences off all post-reset messages.
            db.execute("DELETE FROM messages")
            db.execute("DELETE FROM followups")
            db.execute("DELETE FROM reminders")
            db.execute("DELETE FROM app_state WHERE k<>'context_provider'")
            self.put("session", uuid.uuid4().hex, db)
            self.put("prefs", prefs, db)
            self.put("prefs_version", uuid.uuid4().hex, db)

    def history(self, *, prompt=False, before=None, session=None):
        with self.db() as db:
            current = self.get("session", db=db)
            cutoff = self.get("cutoff", 0, db) if prompt else 0
            rows = db.execute("""
                SELECT * FROM messages WHERE session=? AND id>? AND id<?
                AND (?=0 OR (role IN ('user','assistant') AND created_at>=?))
                ORDER BY id DESC LIMIT ?""",
                (current if prompt else (session or current), cutoff, before or 2**62, int(prompt),
                 time.time() - 86400, 16 if prompt else 100)).fetchall()
        return [dict(r) for r in rows[::-1]]

    def previous_exchange(self, before, now):
        """Optional first reply after a long gap. Never store another copy of the chat."""
        with self.db() as db:
            prefs = self.prefs(db)
            if not (prefs["use_memory"] and prefs["continuity"]):
                return []
            # Bound the scan even after many years. Pair adjacent turns before
            # filtering so a private question also excludes the corresponding reply.
            rows = db.execute("""SELECT id, role, origin, created_at, zh FROM messages
                WHERE session=? AND id>? AND id<? ORDER BY id DESC LIMIT 16""",
                (self.get("session", db=db), self.get("cutoff", 0, db), before)).fetchall()
            if not rows:
                return []
            retired = {r[0] for r in db.execute("""SELECT source_id FROM memories
                WHERE source_id BETWEEN ? AND ? AND state<>'active'
                UNION SELECT e.source_id FROM memory_evidence e JOIN memories m ON e.memory_id=m.id
                WHERE e.source_id BETWEEN ? AND ? AND m.state<>'active'""",
                (rows[-1]["id"], rows[0]["id"])*2)}
        return topics.past_exchanges(rows, retired, now)

    def sessions(self, *, limit=None, before=None):
        with self.db() as db:
            return [dict(r) for r in db.execute("""
                SELECT first.session, substr(first.zh,1,38) AS title,
                       last.created_at, last.id AS last_id
                FROM (SELECT min(id) AS first_id, max(id) AS last_id FROM messages
                      GROUP BY session HAVING max(id)<? ORDER BY last_id DESC LIMIT ?) s
                JOIN messages first ON first.id=s.first_id
                JOIN messages last ON last.id=s.last_id ORDER BY last.id DESC""",
                (before or 2**62, -1 if limit is None else limit))]

    def log(self, role, zh, ja="", emotion="neutral", origin="chat", *, db=None, now=None):
        if db is None:
            with self.db() as conn:
                return self.log(role, zh, ja, emotion, origin, db=conn, now=now)
        fields = dict(session=self.get("session", db=db), role=role, zh=zh, ja=ja,
                      emotion=emotion, origin=origin, created_at=time.time() if now is None else now)
        cur = db.execute("""INSERT INTO messages(session,role,zh,ja,emotion,origin,created_at)
                            VALUES(:session,:role,:zh,:ja,:emotion,:origin,:created_at)""", fields)
        return dict(fields, id=cur.lastrowid)

    def add_reminder(self, title, due, now=None):
        now = time.time() if now is None else now
        if not 0 < len(title.strip()) <= 160 or not now < due < 32503680000:
            raise ValueError("请填写 1 至 160 字的提醒，并选择未来的时间。")
        with self.db() as db:
            db.execute("INSERT INTO reminders(title,due,created_at) VALUES(?,?,?)",
                       (title.strip(), due, now))

    def reminders(self):
        with self.db() as db:
            return [dict(x) for x in db.execute("SELECT * FROM reminders WHERE fired IS NULL ORDER BY due")]

    def cancel(self, id):
        with self.db() as db:
            if not db.execute("DELETE FROM reminders WHERE id=? AND fired IS NULL", (id,)).rowcount:
                raise KeyError(id)

    def accept(self, text, origin, *, defer_recall=False):
        """Store a completed utterance exactly once, before starting inference."""
        self.contact_revision += 1
        now = time.time()
        settings = self.prefs()
        msg = self.log("user", text, origin=origin)
        state = adjust(self.get("affect", BASELINE), now, text)
        self.put("affect", state)
        self.put("last_user", now)
        changes = dict(saved=[], removed=[])
        notice = ""
        command = text.strip().rstrip("。！!，,、 ")
        if command in ("先别打扰我", "暂停主动联系", "暂停主动交谈", "一小时内别打扰我"):
            if settings["proactive"]:
                self.snooze(True, now)
                notice = "已暂停主动联系一小时。设置好的提醒仍会准时出现。"
            else:
                notice = "主动联系已关闭。"
        elif command in ("恢复主动联系", "恢复主动交谈"):
            self.snooze(False, now)
            notice = "已取消暂停，仍会遵守静默时段。" if settings["proactive"] else "主动联系已关闭，可在「提醒」中开启。"
        try:
            reminder = None if notice else parse_reminder(text, now)
            if reminder:
                title, due = reminder
                self.add_reminder(title, due, now)
                stamp = datetime.fromtimestamp(due).strftime("%m 月 %d 日 %H:%M:%S")
                notice = f"已安排在 {stamp} 提醒你「{title}」。"
        except ValueError as e:
            notice = str(e)
        explicit_forget = erase_request(text)
        enabled = settings["use_memory"] and settings["auto_memory"]
        if not notice and (enabled or explicit_forget):
            changes = self.memory.observe(text, msg["id"], msg["session"], erase_only=not enabled)
        if changes["removed"] or explicit_forget:
            self.barrier()
        if explicit_forget and not notice:
            notice = ("相关记忆已移除。原对话仍可在记录中查看。" if changes["removed"]
                      else "没有找到匹配的记忆，可以在记忆页核对。")
            if changes["saved"]:
                notice += "已另外保存新的内容。"
        recalled = self.memory.recall(text) if settings["use_memory"] and not notice and not defer_recall else []
        recalled = self.combine(changes, recalled)
        return dict(message=msg, affect=state, changes=changes, recalled=recalled, notice=notice)

    @staticmethod
    def combine(changes, recalled):
        saved_ids = {x["id"] for x in changes["saved"]}
        recalled = changes["saved"][:6] + [x for x in recalled if x["id"] not in saved_ids]
        return recalled[:6]

    def finish(self, zh, ja, emotion, origin="chat", *, cues=None, topic=None, now=None):
        if emotion not in MOODS:
            emotion = "neutral"
        strength = cues[-1]["strength"] if cues else .55
        state = after_reply(self.affect(), emotion, strength)
        with self.db() as db:
            self.put("affect", state, db)
            message = self.log("assistant", zh, ja, emotion, origin, db=db, now=now)
            if cues:
                db.execute("INSERT INTO message_playback VALUES (?,?)",
                           (message["id"], json.dumps(cues, ensure_ascii=False, separators=(",", ":"))))
            if topic:
                # Commit the message, playback and deduplication state together.
                self.mark_topic(topic.get("id"), message["created_at"], db=db)
        return message

    def playback(self, message_id):
        """Recover the exact recorded sequence. Older logs contain only text and final mood."""
        with self.db() as db:
            row = db.execute("""SELECT m.zh,m.ja,m.emotion,p.cues FROM messages m
                LEFT JOIN message_playback p ON p.message_id=m.id
                WHERE m.id=? AND m.role='assistant' AND m.ja<>''""", (message_id,)).fetchone()
        if not row:
            raise KeyError(message_id)
        if row["cues"]:
            return json.loads(row["cues"])
        return plan([(row["emotion"], row["zh"], row["ja"])])

    def due(self, now):
        """An explicit reminder is independent from optional conversation starters."""
        with self.db() as db:
            r = db.execute("SELECT id,title FROM reminders WHERE fired IS NULL AND due<=? ORDER BY due LIMIT 1",
                           (now,)).fetchone()
            if not r:
                return None
            # A different poller or cancellation may have won since the read.
            db.execute("BEGIN IMMEDIATE")
            claim = db.execute("UPDATE reminders SET fired=? WHERE id=? AND fired IS NULL AND due<=?",
                               (now, r["id"], now))
            if claim.rowcount != 1:
                return None
            message = self.log("system", "到时间了，" + r["title"], origin="reminder", db=db, now=now)
        self.contact_revision += 1
        return message

    def snooze(self, paused, now):
        self.contact_revision += 1
        self.put("paused_until", now + 3600 if paused else 0)

    def initiative(self, now, db=None):
        if db is None:
            with self.db() as conn:
                return self.initiative(now, conn)
        midnight = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
        today = db.execute("""SELECT count(*) FROM messages WHERE origin='proactive'
                              AND created_at>=? AND created_at<?""",
                           (midnight.timestamp(), (midnight + timedelta(days=1)).timestamp())).fetchone()[0]
        last = self.get("last_prompt", 0, db)
        paused = self.get("paused_until", 0, db)
        retry = self.get("contact_retry", 0, db)
        return dict(today=today, last=last, waiting=bool(last and self.get("last_user", 0, db) <= last),
                    paused_until=paused if paused > now else 0, retry_after=retry if retry > now else 0)

    def invited_topic(self, now, *, online=False):
        with self.db() as db:
            return self._opening(db, self.prefs(db), now, online, invited=True)

    def next_topic(self, now, idle, *, background=False, online=False):
        """Check the contact window. The model chooses the subject at generation time."""
        with self.db() as db:
            prefs = self.prefs(db)
            if (not prefs["proactive"] or idle < prefs["idle"] or quiet(prefs, now)
                    or (background and not prefs["background"])):
                return
            state = self.initiative(now, db)
            if (state["paused_until"] or state["retry_after"] or state["waiting"] or state["today"] >= prefs["daily_limit"]
                    or (state["last"] and now - state["last"] < prefs["cooldown"] * 60)
                    or now - self.get("last_user", 0, db) < prefs["idle"]):
                return
            return self._opening(db, prefs, now, online, invited=False)

    def _opening(self, db, prefs, now, online, *, invited):
        mode = prefs["topic_mode"]
        if mode == "fresh":
            return {"mode": "fresh"} if online else None
        if prefs["use_memory"] and (not invited or mode == "memory" or not online):
            # Respect explicitly dated follow-ups without turning every preference into an assignment.
            rows = db.execute("""SELECT m.* FROM memories m LEFT JOIN followups f ON m.id=f.memory_id
                WHERE m.state='active' AND m.follow_at BETWEEN ? AND ?
                AND (f.sent IS NULL OR f.sent<m.follow_at)
                ORDER BY m.importance DESC,m.follow_at,m.id LIMIT 80""", (now-7*86400, now))
            for row in rows:
                item = self.memory._public(row)
                if topics.safe_topic(item):
                    return item
            if mode == "memory" or not online:
                candidates = self._candidates(db, now, age=0 if invited else prefs["idle"])
                return next(candidates, None)
        if mode == "mixed" and online:
            return {"mode": "mixed"}

    def _candidates(self, db, now, *, age=0, profile=False):
        rows = db.execute("""SELECT m.* FROM memories m LEFT JOIN followups f ON m.id=f.memory_id
            WHERE m.state='active' AND m.follow_at IS NULL AND m.updated_at<=?
            AND m.kind IN ('goal','episode','preference','self','relationship','fact')
            AND (f.sent IS NULL OR f.sent<=?)
            ORDER BY m.importance DESC,m.updated_at DESC,m.id DESC LIMIT 160""", (now-age, now-7*86400))
        for row in rows:
            item = self.memory._public(row)
            if not topics.safe_topic(item, profile=profile):
                continue
            # Manually entered plans may have a date in the text but no follow_at.
            if (follow_time(item["content"], item["updated_at"]) or 0) <= now:
                yield item

    def opening_context(self, topic, now):
        """Use only visible evidence. Previous openings guide novelty, never topic selection."""
        if topic.get("mode") == "fresh":
            return [], []
        if "id" in topic:
            return [], [topic]
        messages = self.history(prompt=True)
        with self.db() as db:
            use_memory = self.prefs(db)["use_memory"]
            excluded = set()
            if use_memory and messages:
                excluded = {r[0] for r in db.execute("""SELECT source_id FROM memories
                    WHERE source_id>=? AND (state!='active' OR follow_at IS NOT NULL)""",
                    (messages[0]["id"],))}
            history = topics.recent_context(messages, excluded)
            notes = topics.select_memories(self._candidates(db, now, profile=True), history) if use_memory else []
        return history, notes

    def previous_openings(self):
        with self.db() as db:
            return [r[0] for r in db.execute("""SELECT zh FROM messages WHERE session=? AND id>?
                    AND role='assistant' AND origin IN ('invited','proactive') ORDER BY id DESC LIMIT 5""",
                    (self.get("session", db=db), self.get("cutoff", 0, db)))]

    def mark_topic(self, memory_id, now, *, db=None):
        if db is None:
            with self.db() as conn:
                return self.mark_topic(memory_id, now, db=conn)
        if memory_id is not None:
            db.execute("INSERT OR REPLACE INTO followups VALUES(?,?)", (memory_id, now))
        self.put("contact_retry", 0, db)
        self.put("last_prompt", now, db)
