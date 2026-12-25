"""Local, source-traceable memories. Only call observe() on a final user utterance.

SQLite stores sparse terms and local embedding vectors independently of the
model used to compose replies.
"""

from __future__ import annotations

import math
import re
import sqlite3
import time
import unicodedata
import logging
from contextlib import contextmanager
from dataclasses import dataclass
from heapq import nlargest
from pathlib import Path

from . import events, semantic

KINDS = ("fact", "preference", "episode", "emotion", "goal", "relationship", "self")
MAX_CONTENT = 500
_FIELDS = ("id", "content", "kind", "importance", "slot", "source_id",
           "source_text", "session_id", "created_at", "updated_at", "origin", "state",
           "confidence", "reinforcements", "follow_at")


def _fold(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold().strip()


def _key(text: str) -> str:
    return re.sub(r"[\s，,。.!！、：:「」“”\"'？?]+", "", _fold(text))


def _fingerprint(text, kind):
    return ("@self|" if kind == "self" else "") + _key(text)


# The category also supplies a feature when its name is absent in a sentence.
_CONCEPTS = {
    "name": r"名字|姓名|称呼|昵称|网名|叫什么|叫啥|我是谁|怎么叫我|my name",
    "location": r"居住|住在|住哪|住的|住址|城市|搬到|搬家|哪里人|哪儿人",
    "birthday": r"生日|出生|生辰",
    "job": r"职业|工作|上班|干什么的|做什么的",
    "major": r"专业|学的|学什么|读什么",
    "preference": r"喜欢|偏好|爱好|兴趣|最爱|爱吃|爱喝|讨厌|口味|不爱|喜好|偏爱",
    "goal": r"目标|打算|计划|理想|愿望|想做|准备做|待办",
    "episode": r"上次|那天|发生|经历|聊了|谈过|近况|约定|说好|之前聊",
    "relationship": r"咱们|我们俩|你和我|我和你|第一次见面|我们之间|关系",
    "self": r"你说过|你喜欢|你觉得|你答应|你的观点|你的想法",
    "emotion": r"心情|感受|感觉|情绪|开心|失落|难过|心事|烦恼",
    "exam": r"考试|备考|复习|考研|高考|考证|考得|考的|考前|应试",
    "stress": r"焦虑|压力|紧张|担心|不安|忐忑|紧绷|崩溃",
    "beverage": r"饮料|饮品|喝|咖啡|可乐|红茶|绿茶|奶茶|美式|拿铁|果汁",
    "pet": r"宠物|小猫|猫咪|狗狗|养猫|养狗|小狗",
    "time": r"时间旅行|穿越时空|时间机器|世界线|时空旅行",
}


def _features(text: str, kind: str = "", slot: str | None = None) -> dict[str, float]:
    """Character unigrams, adjacent pairs, whole words and a small synonym lexicon."""
    text = _fold(text)
    tags = {name for name, pattern in _CONCEPTS.items() if re.search(pattern, text)}
    if not kind:
        # Specific objects should not match siblings solely through their parent category.
        if not re.search(r"饮料|饮品|喝", text):
            tags.discard("beverage")
        if "pet" in tags:
            tags.discard("name")
    if kind in _CONCEPTS:
        tags.add(kind)
    if slot in _CONCEPTS:
        tags.add(slot)
    words = {f"#{tag}": 2.0 for tag in tags}
    # Leave boundaries in place so removed words never create artificial pairs.
    text = re.sub(r"还记得|你记得|告诉我|知道吗|可以吗|什么|怎么|有没有|是不是|"
                  r"之前|以前|最近|那个|这个|一个|一下|今天|昨天|明天|[我你他的了呢啊吗嘛呀么吧]", " ", text)
    for token in re.findall(r"[一-鿿ぁ-ヿ]+|[a-z0-9_]+", text):
        if token.isascii():
            words[token] = 1.6
        else:
            for i, char in enumerate(token):
                if char not in "在是也很有不想要最就对和都个上好会还说":
                    words[char] = 0.45
                if i:
                    words[token[i - 1:i + 1]] = 1.0
    return words


@dataclass(frozen=True)
class _Item:
    content: str
    kind: str = "fact"
    importance: int = 3
    slot: str | None = None


_NAME = re.compile(
    r"^(?:我(?:的)?(?:名字|姓名|昵称|网名)(?:叫做|叫|是|改成|改为)|我(?:现在|改名)?叫(?:做)?|"
    r"(?:以后|今后)?(?:你可以|可以|请你|请|就|你就)?叫我|my name is |call me )"
    r"(?!什么|啥|你|他|她|自己|做什么|起床|起来|吃饭|一声|帮忙)\s*([\w·・-][\w ·・-]{0,23}?)(?:就好|就行|就可以|好了|吧)?$", re.I)
_FACTS = {
    "birthday": r"我(?:的)?(?:生日|生辰|出生日期)(?:是|在|[:：])?\s*\d|我(?:是)?\d{1,4}年.{0,12}出生",
    "location": r"我(?:目前|现在|一直|最近|刚刚|已经|刚)?(?:居住在|住在|住到|搬到|搬去了?|搬家到|定居在|生活在).+",
    "major": r"我(?:的)?专业(?:是|为|改成|改为).+",
    "job": r"我(?:的)?(?:职业|工作)(?:是|为|改成|改为).+|我(?:目前|现在)?(?:是|做)(?:一名|一个)?"
           r".{0,16}(?:专业|工程师|程序员|医生|护士|学生|研究生|教师|老师|设计师|研究员|记者|画师|作家|上班族)$",
}
_TASTE = re.compile(
    r"^(?:我(?:现在|一直|特别|非常|挺|很|已经|其实|也|还是|比较|更)*)?"
    r"(最喜欢|最爱|不再喜欢|不喜欢|不爱|讨厌|喜欢|偏爱|爱吃|爱喝|爱看|爱听|爱玩)"
    r"(.+?)(?:了|啦)?$")
_CATEGORY = re.compile(r"^的(.{1,12}?)(?:现在|已经)?(?:是|叫|改成|换成)")
_MOOD = re.compile(
    r"^(?:我|这几天|昨天|最近|今天|现在|刚刚|一直|心里|心情|过得|感到|感觉|有点|特别|很|挺|真的|好|压力)*"
    r"(?:压力(?:有点|很|太|挺|好|特别)?大|紧张|焦虑|开心|不开心|高兴|心烦|沮丧|难过|低落|失落|"
    r"伤心|崩溃|害怕|孤独|孤单|失眠|不安|兴奋|疲惫|累|幸福|担心|糟糕|不太开心|不太?好$)")
_GOAL = re.compile(r"^(?:我|我们)(?:最近|今年|下周|明年|接下来|以后|现在)?"
                   r"(?:的?(?:目标|计划|理想|愿望|梦想)是|计划|打算|希望能|想要?学|准备(?:去|开始|做)).+")
_EPISODE = re.compile(
    r"^(?:今天|昨天|明天|后天|刚才|上次|最近|这几天|下周|上周|这个月|上个月|明年|今年)?"
    r"(?:我(?:们|和你|俩)?|咱们)(?:刚刚|刚才|刚|已经|之前|正在|最近|今天|昨天|明天|后天|上次|[下上这]?周[一二三四五六日天]?|今年|明年|现在|这几天)?"
    r"(?:在?准备|在?备考|在?复习|在?学|在?研究|在?做|完成|做完|第一次|通过|考上|参加|聊了|聊的|聊过|讨论|谈过|"
    r"约好|说好|决定|毕业|入职|辞职|失业|出差|生病|养了|收养|领养|(?:有|要|得去).{0,8}(?:考试|面试|比赛|答辩|开会|演讲))")


def _subject(obj: str) -> str:
    obj = _CATEGORY.sub("", obj)
    return _key(re.sub(r"^(?:的是)?(?:吃|喝|看|听|玩)?", "", obj))


def _classify(clause: str) -> _Item | None:
    s = re.sub(r"^(?:更正(?:一下)?|准确地说|其实|对了|记错了|不过|但(?:是)?|还有|另外)[：: ]*", "", clause)
    if match := _NAME.fullmatch(s):
        return _Item("我叫" + match[1].strip(), "fact", 5, "name")
    for slot, pattern in _FACTS.items():
        if re.match(pattern, s):
            return _Item(s, "fact", 4, slot)
    if match := re.fullmatch(r"我(?:家|养了?一只|有一只)?的?(?:小)?(猫|狗|宠物)(?:咪|狗)?(?:名字)?叫(.{1,20})", s):
        return _Item(s, "fact", 4, "pet:" + match[1])
    if match := re.fullmatch(r"我(?:养了?|有)一只叫.{1,20}的(?:小)?(猫|狗|宠物)(?:咪|狗)?", s):
        return _Item(s, "fact", 4, "pet:" + match[1])
    if match := re.fullmatch(r"(?:我(?:现在|最近|已经|以后)*|已经|最近|现在)(?:不再|不)(?:喝|吃)(.{1,20})了", s):
        return _Item(s, "preference", 4, "taste:" + _subject(match[1]))
    if match := _TASTE.fullmatch(s):
        verb, obj = match.groups()
        if obj in ("你", "你了", "我", "她", "他", "它", "这个", "这样", "那个", "的", "什么"):
            return None
        if verb.startswith("最"):
            category = _CATEGORY.match(obj)
            informal = {"喝": "饮料", "吃": "食物", "听": "音乐", "玩": "游戏"}
            slot = "favorite:" + (_key(category[1]) if category else informal.get(obj[0], "general"))
        else:
            slot = "taste:" + _subject(obj)
        return _Item(s if s.startswith("我") else "我" + s, "preference", 4, slot)
    if re.match(r"^我(?:的)?(?:兴趣|爱好|喜好)是.+|^我对.+(?:感兴趣|很有兴趣)", s):
        return _Item(s, "preference", 4)
    if _MOOD.match(s):
        return _Item(s, "emotion", 2)
    if _GOAL.match(s):
        return _Item(s, "goal", 4)
    if _EPISODE.match(s):
        return _Item(s, "episode", 3)
    return None


_SECRET = re.compile(
    r"密码|密钥|验证码|身份证|银行卡|信用卡|手机号|家庭住址|门禁码|口令|passw(?:or)?d|"
    r"私钥|助记词|护照|邮箱|电子邮件|[\w.+-]+@[\w.-]+\.\w+|病历|诊断书|社保号|电话号码|"
    r"账户号码|详细地址|令牌|\b(?:token|secret|pin)\s*[:=]|https?://\S+|"
    r"api[ _-]?key|access[ _-]?token|bearer\s|sk-[a-z0-9_-]{12,}|(?<!\d)(?:\d[ -]?){11,19}(?!\d)", re.I)
_OPT_OUT = re.compile(
    r"保密|(?:别(?!再记住)|不要|不用|不许|请勿|禁止|不必)(?:再|帮我|把[^，。！？]{0,18})?"
    r"(?:记|存|保存|保留|写入|加入记忆|归档)")
_UNSURE = re.compile(r"如果|假如|假设|假装|比如|举例|例如|可能|也许|或许|大概|开玩笑|"
                     r"扮演|以下是|据说|听说|难道|是不是|记不记得|有没有|什么|哪里|哪儿|哪个|哪种|[？?谁吗呢]|"
                     r"别记|不要记|不用记|不要保存|别保存|不许记|不要记录|"
                     r"助手[:：]|系统[:：]|assistant\s*:|system\s*:", re.I)
_REMEMBER = re.compile(r"^(?:请你?|麻烦你?)?(?:帮我)?(?:记住|记下|记好|记一下|记得保存|记到记忆里|不要忘记|别忘了)[ ：:]*")
_FORGET = re.compile(r"^(?:请你?|麻烦你?)?(?:帮我)?(?:忘掉|忘了|忘记|删除|删掉|清除|移除|别再记住)[ ：:]*"
                     r"(?:所有)?(?:关于|有关)?(.+?)"
                     r"(?:(?:的|相关的?)?(?:这件事|这条记忆|记忆|信息|事情|记录|这条|这点|这回事|事))?(?:吧)?$")
_OBJECT_FIRST = re.compile(r"^(?:请你?)?把(.+?)(?:忘掉|忘了|忘记|删除|删掉|清除|移除)(?:吧)?$")


def contains_profile(text):
    """Never hide editable profile fields inside free-form episodes."""
    return any(item and item.slot for item in
               (_classify(part.strip()) for part in re.split(r"[,，。！!；;\n]", text) if part.strip()))


def _instructions(text: str):
    """Require a direct assertion. A question anywhere in a sentence vetoes it."""
    if _SECRET.search(text) or re.search(r'[“「『"][^”」』"]*[,，。\n]', text):
        return
    if _OPT_OUT.search(text):
        # Opting out of storage may be part of a valid erase request.
        for sentence in re.split(r"(?<=[。！？!?；;\n])", text):
            if re.search(r"如果|假如|可能|假设|比如|举例|[？?吗呢]", sentence):
                continue
            for part in re.split(r"[,，]", sentence):
                clause = part.strip().rstrip("。！!;；")
                if match := _FORGET.fullmatch(clause) or _OBJECT_FIRST.fullmatch(clause):
                    yield None, match[1], part
        return
    for sentence in re.split(r"(?<=[。！？!?；;\n])", text):
        if _UNSURE.search(sentence):
            continue
        statement = sentence.strip().rstrip("。！!;；")
        pieces = re.split(r"[,，]", statement)
        command = any(_FORGET.fullmatch(p.strip()) or _OBJECT_FIRST.fullmatch(p.strip()) for p in pieces)
        if not command and not contains_profile(statement) and (event := events.event_kind(statement)):
            yield _Item(statement, event, 4), None, sentence.strip()
            continue
        explicit = False
        first_person = False
        for piece in re.split(r"[,，]", sentence):
            raw = piece.strip()
            clause = raw.rstrip("。！!;；\n ").strip()
            if match := _REMEMBER.match(clause):
                explicit = True
                clause = clause[match.end():].strip()
            if not clause or len(clause) > MAX_CONTENT:
                continue
            if match := _OBJECT_FIRST.fullmatch(clause):
                clause = "忘掉" + match[1]
            if match := _FORGET.fullmatch(clause):
                if not explicit:
                    yield None, match[1], raw
                continue
            if first_person and re.match(r"^(?:生日是|职业是|住在|专业是|名字叫|最喜欢|喜欢|不喜欢|更喜欢)", clause):
                clause = "我" + clause
            item = _classify(clause)
            if not item and not command and (event := events.event_kind(clause)):
                item = _Item(clause,event,4)
            if not (first_person or explicit) and item and item.kind == "preference" and "我" not in clause and not (
                    re.search(r"(?:已经|现在|最近)不(?:再)?[喝吃]", clause) and not re.search(r"他|她|同事|朋友", sentence)):
                continue
            if explicit:
                item = _Item(item.content, item.kind, 5, item.slot) if item else _Item(clause, "fact", 5)
            if item:
                first_person = "我" in item.content
                yield item, None, raw
            elif not explicit:
                first_person = False


def erase_request(text: str) -> bool:
    """Distinguish an erase request from a question or a negative injunction."""
    return any(target for _, target, _ in _instructions(text))


class Memory:
    """A file-backed memory store. Writes and index maintenance are atomic."""

    def __init__(self, db_path: str):
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection(initialize=True) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS memories(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, content TEXT NOT NULL,
                    kind TEXT NOT NULL, importance INTEGER NOT NULL,
                    slot TEXT UNIQUE, fingerprint TEXT NOT NULL UNIQUE,
                    source_id INTEGER, source_text TEXT, session_id TEXT,
                    created_at REAL NOT NULL, updated_at REAL NOT NULL,
                    magnitude REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS memory_terms(
                    memory_id INTEGER REFERENCES memories(id) ON DELETE CASCADE,
                    term TEXT NOT NULL, weight REAL NOT NULL,
                    PRIMARY KEY(memory_id, term)
                ) WITHOUT ROWID;
                CREATE INDEX IF NOT EXISTS memory_lookup ON memory_terms(term);
            """)
            semantic.initialize(db)

    @contextmanager
    def _connection(self, *, write=False, initialize=False, timeout=10):
        db = sqlite3.connect(self.path, timeout=timeout)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            # WAL persists in the database. synchronous is local to each connection.
            try:
                mode = db.execute("PRAGMA journal_mode=WAL" if initialize else "PRAGMA journal_mode")
                if mode.fetchone()[0] == "wal":
                    db.execute("PRAGMA synchronous=NORMAL")
            except sqlite3.OperationalError:
                # Read-only or unsupported stores can retain SQLite's defaults.
                pass
            with db:
                if write:
                    db.execute("BEGIN IMMEDIATE")
                yield db
        finally:
            db.close()

    @staticmethod
    def _public(row):
        return {key: row[key] for key in _FIELDS}

    @classmethod
    def _fetch(cls, db, id):
        row = db.execute("SELECT * FROM memories WHERE id=?", (id,)).fetchone()
        if row is None:
            raise KeyError(id)
        return cls._public(row)

    @staticmethod
    def _validate(content, kind, importance):
        if not isinstance(content, str) or not _key(content) or len(content) > MAX_CONTENT:
            raise ValueError(f"记忆需要 1 至 {MAX_CONTENT} 个字符")
        if kind not in KINDS:
            raise ValueError("未知的记忆类型")
        if type(importance) is not int or not 1 <= importance <= 5:
            raise ValueError("重要度应为 1 至 5 的整数")

    @classmethod
    def _save(cls, db, item: _Item, source_id=None, source_text=None, session_id=None, edit_id=None):
        cls._validate(item.content, item.kind, item.importance)
        features = _features(item.content, item.kind, item.slot)
        norm = math.sqrt(sum(w * w for w in features.values())) or 1
        now = time.time()
        values = (item.content, item.kind, item.importance, item.slot, _fingerprint(item.content,item.kind),
                  source_id, source_text, session_id, now, norm)
        try:
            if edit_id is None:
                edit_id = db.execute("""
                    INSERT INTO memories(content,kind,importance,slot,fingerprint,source_id,source_text,
                                         session_id,updated_at,magnitude,created_at,origin)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""", (*values, now, "rule" if source_id else "manual")).lastrowid
                if source_id:
                    db.execute("UPDATE memories SET confidence=.9 WHERE id=?", (edit_id,))
            else:
                db.execute("""
                    UPDATE memories SET content=?, kind=?, importance=?, slot=?, fingerprint=?,
                       source_id=?, source_text=?, session_id=?, updated_at=?, magnitude=? WHERE id=?
                """, (*values, edit_id))
                db.execute("DELETE FROM memory_terms WHERE memory_id=?", (edit_id,))
        except sqlite3.IntegrityError as exc:
            raise ValueError("已存在同一条记忆或同一项资料，请编辑原记录") from exc
        db.executemany("INSERT INTO memory_terms VALUES(?,?,?)",
                       ((edit_id, term, w) for term, w in features.items()))
        return cls._fetch(db, edit_id)

    @classmethod
    def _revoke(cls, db, row):
        """Invalidate overlapping evidence, without erasing another clause in the same message."""
        if row["source_id"] is None:
            return
        parts = db.execute("SELECT source_id,quote FROM memory_evidence WHERE memory_id=?",
                           (row["id"],)).fetchall()
        for source_id, quote in parts or [(row["source_id"], _key(row["source_text"] or row["content"]))]:
            if not quote:
                continue
            db.execute("""DELETE FROM memories WHERE id<>? AND id IN (
                SELECT memory_id FROM memory_evidence WHERE source_id=?
                AND (instr(quote,?)>0 OR instr(?,quote)>0))""", (row["id"],source_id,quote,quote))
        db.execute("DELETE FROM memory_evidence WHERE memory_id=?", (row["id"],))

    @classmethod
    def _forget(cls, db, target):
        target = re.sub(r"^与(.+?)有关(?:的)?$", r"\1", target)
        key = _key(re.sub(r"^我(?:以前|之前|曾经)", "我", target))
        slot = next((name for name in ("name", "location", "birthday", "job", "major")
                     if re.fullmatch(r"(?:我的?|之前的?)?(?:" + _CONCEPTS[name] + ")", key)), None)
        if slot:
            rows = db.execute("""SELECT * FROM memories WHERE slot=? OR EXISTS (
                SELECT 1 FROM memories AS profile WHERE profile.slot=?
                AND instr(memories.fingerprint,profile.fingerprint)>0)""", (slot,slot)).fetchall()
        elif len(key) >= 2 and key not in {"所有", "全部", "一切", "之前", "刚才", "我的", "所有的", "全部的",
                                           "这件", "那件", "这条", "那条", "这个", "那个", "刚刚", "这些", "那些"}:
            preference = _TASTE.fullmatch(key)
            taste = "taste:" + _subject(preference[2]) if preference else None
            rows = db.execute("SELECT * FROM memories WHERE instr(fingerprint, ?)>0 OR slot=?",
                              (key, taste)).fetchall()
            if not rows and events._EVENT.search(key) and events._PLAN.search(key):
                def event_key(value):
                    return re.sub(r"(?:我要去|要去|去|我的|我|要|得)", "", value)
                rows = [r for r in db.execute("SELECT * FROM memories WHERE kind IN ('goal','episode')")
                        if event_key(key) in event_key(r["fingerprint"])]
        else:
            return []
        for row in rows:
            cls._revoke(db, row)
            db.execute("DELETE FROM memories WHERE id=?", (row["id"],))
        return [cls._public(r) for r in rows]

    @staticmethod
    def _conflicts(db, item):
        """A favorite drink and its later rejection use different slots."""
        if item.kind != "preference" or not (taste := _TASTE.fullmatch(item.content)):
            return []
        subject = _subject(taste[2])
        if not subject:
            return []
        rows = db.execute("""SELECT * FROM memories WHERE (slot LIKE 'taste:%' OR slot LIKE 'favorite:%')
                             AND slot!=? AND instr(fingerprint,?) > 0""", (item.slot, subject))
        negative = ("不喜欢", "不爱", "不再喜欢", "讨厌")
        return [row for row in rows
                if (old := _TASTE.fullmatch(row["content"])) and _subject(old[2]) == subject
                and (taste[1] in negative) != (old[1] in negative)]

    def observe(self, text: str, source_id: int, session_id: str, *, erase_only=False) -> dict:
        saved, removed = [], []
        with self._connection(write=True) as db:
            if not erase_only and not (_SECRET.search(text) or _UNSURE.search(text) or _OPT_OUT.search(text) or erase_request(text)):
                if topic := events.resolved_topic(text):
                    plans = db.execute("""SELECT id FROM memories WHERE state='active'
                        AND (kind='goal' OR follow_at IS NOT NULL) AND instr(content,?)>0""", (topic,)).fetchall()
                    if len(plans) == 1:
                        db.execute("UPDATE memories SET state='completed',slot=NULL,follow_at=NULL WHERE id=?",
                                   (plans[0][0],))
            for item, target, raw in _instructions(text):
                if target:
                    removed.extend(self._forget(db, target))
                    continue
                if erase_only or not _key(item.content) or len(item.content) > MAX_CONTENT:
                    continue
                duplicate = db.execute("SELECT * FROM memories WHERE fingerprint=?",
                                       (_fingerprint(item.content,item.kind),)).fetchone()
                if duplicate and duplicate["state"] == "active":
                    if duplicate["source_id"] != source_id or duplicate["session_id"] != session_id:
                        db.execute("""UPDATE memories SET reinforcements=reinforcements+1,last_recalled=?
                                      WHERE id=?""", (time.time(), duplicate["id"]))
                    continue
                if duplicate:
                    db.execute("DELETE FROM memories WHERE id=?", (duplicate["id"],))
                conflicts = self._conflicts(db, item)
                if previous := db.execute("SELECT * FROM memories WHERE slot=?", (item.slot,)).fetchone():
                    conflicts.append(previous)
                archive = []
                for old in conflicts:
                    removed.append(self._public(old))
                    if old["kind"] == "preference" and old["source_id"] != source_id:
                        db.execute("UPDATE memories SET state='superseded',slot=NULL WHERE id=?", (old["id"],))
                        archive.append(old["id"])
                    else:
                        db.execute("DELETE FROM memories WHERE id=?", (old["id"],))
                new = self._save(db, item, source_id, raw, session_id)
                db.executemany("UPDATE memories SET replaced_by=? WHERE id=?", ((new["id"], i) for i in archive))
                if item.kind in ("goal", "episode", "relationship"):
                    when = events.follow_time(item.content, time.time())
                    if when:
                        db.execute("UPDATE memories SET follow_at=? WHERE id=?", (when, new["id"]))
                        new = self._fetch(db, new["id"])
                saved.append(new)
        # A user can correct themselves in the same message.
        new_ids = {x["id"] for x in saved}
        deleted = {x["id"] for x in removed}
        return {"saved": [x for x in saved if x["id"] not in deleted],
                "removed": [x for x in removed if x["id"] not in new_ids]}

    def add(self, content: str, kind: str = "fact", importance: int = 3, *,
            source_id=None, source_text=None, session_id=None) -> dict:
        self._validate(content, kind, importance)
        content = content.strip()
        parsed = _classify(content.rstrip("。！!")) if kind != "self" else None
        with self._connection(write=True) as db:
            return self._save(db, _Item(content, kind, importance, parsed.slot if parsed else None),
                              source_id, source_text, session_id)

    def update(self, id: int, content: str, importance: int) -> dict:
        with self._connection(write=True) as db:
            old = self._fetch(db, id)
            self._validate(content, old["kind"], importance)
            content = content.strip()
            if old["content"] == content:
                # A priority change preserves attribution. A rewrite is a new user assertion.
                return self._save(db, _Item(content, old["kind"], importance, old["slot"]),
                                  old["source_id"], old["source_text"], old["session_id"], id)
            parsed = _classify(content.rstrip("。！!")) if old["kind"] != "self" else None
            self._revoke(db, old)
            db.execute("""UPDATE memories SET origin='manual',follow_at=NULL,confidence=1,
                          reinforcements=0,last_recalled=0 WHERE id=?""", (id,))
            return self._save(db, _Item(content, old["kind"], importance,
                              parsed.slot if parsed and old["state"]=='active' else None),
                              edit_id=id)

    def delete(self, id: int) -> dict:
        with self._connection(write=True) as db:
            old = self._fetch(db, id)
            self._revoke(db, old)
            db.execute("DELETE FROM memories WHERE id=?", (id,))
            return old

    def clear(self):
        with self._connection(write=True) as db:
            db.execute("DELETE FROM memories")

    def count(self) -> int:
        """The status line needs only a count, never the full text of a profile."""
        with self._connection() as db:
            return db.execute("SELECT count(*) FROM memories WHERE state='active'").fetchone()[0]

    def list(self, query: str = "", *, archived=False, limit=None, offset=0, archived_only=False) -> list[dict]:
        if (limit is not None and (type(limit) is not int or limit < 0)
                or type(offset) is not int or offset < 0):
            raise ValueError("分页参数应为非负整数")
        where, order = "state='active'", "updated_at DESC, id DESC"
        if archived_only:
            where = "state<>'active'"
        elif archived:  # Preserve the legacy combined list with active memories first.
            where, order = "1", "state='active' DESC, " + order
        params = []
        if term := _key(query):
            where += " AND instr(fingerprint,?)>0"
            params.append(term)
        params.extend((-1 if limit is None else limit, offset))
        with self._connection() as db:
            rows = db.execute(f"SELECT * FROM memories WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?", params)
            return [self._public(r) for r in rows]

    def recall(self, query: str, limit: int = 6, *, dense=True, profile=True) -> list[dict]:
        """Rank lexical cosine similarity, importance and kind-specific recency.

        Contextual forgetting changes ranking, never deletes the user's records.
        """
        if limit <= 0:
            return []
        tokens = _features(query[:180])
        broad = not query.strip() or re.search(r"(?:记得|记住)(?:了|些|了些)?什么|关于我的记忆|哪些记忆|了解我", query)
        vectors = {}
        if dense and not broad and len(_key(query)) >= 3 and not _SECRET.search(query):
            try:
                vectors = semantic.nearest(self, query)
            except Exception as exc:
                logging.getLogger("amadeus").warning("Semantic recall unavailable: %s", type(exc).__name__)
        now = time.time()

        def score(row):
            days = max(0, now - max(row["updated_at"], row["last_recalled"])) / 86400
            half_life = {"emotion": 1, "episode": 14, "goal": 60, "relationship": 365}.get(row["kind"], 180)
            strength = min(3., math.log2(1 + row["reinforcements"]))
            freshness = 0.5 ** (days / (half_life * (1 + .4 * strength)))
            dense_score = max(0., vectors.get(row["id"], 0.) - .32)
            relevance = row["similarity"] + 1.7 * dense_score
            return (relevance * (.75 + .25 * row["confidence"]) + .055 * row["importance"] +
                    .14 * freshness + .035 * strength,
                    row["updated_at"], row["id"])

        with self._connection() as db:
            if broad:
                # Rank every active memory but only load the winning texts.
                # A shared read snapshot keeps an intervening edit out of this answer.
                db.execute("BEGIN")
                rows = db.execute("""SELECT id,kind,updated_at,last_recalled,reinforcements,
                                  importance,confidence,0 AS similarity FROM memories WHERE state='active'""")
                return [self._fetch(db, r["id"]) for r in nlargest(limit, rows, key=score)]
            if not tokens:
                rows = []
            else:
                magnitude = math.sqrt(sum(w*w for w in tokens.values()))
                params = [value for key, weight in tokens.items() for value in (key, weight / magnitude)]
                pairs = ",".join(["(?,?)"] * len(tokens))
                # Start with matching terms even when the state index is present.
                # Keep text and source excerpts out of the aggregation and sort.
                rows = db.execute(f"""
                    WITH query_terms(term,weight) AS (VALUES {pairs}), scores AS (
                        SELECT t.memory_id, sum(q.weight * t.weight) AS raw
                        FROM query_terms q JOIN memory_terms t ON t.term=q.term GROUP BY t.memory_id
                    ), matches AS (
                        SELECT m.id, s.raw / m.magnitude AS similarity
                        FROM scores s CROSS JOIN memories m ON m.id=s.memory_id
                        WHERE m.state='active'
                        ORDER BY similarity DESC, m.updated_at DESC, m.id DESC LIMIT 256
                    )
                    SELECT m.*, similarity FROM matches JOIN memories m ON m.id=matches.id
                """, params).fetchall()
                rows = [r for r in rows if r["similarity"] >= 0.045]
            if missing := set(vectors).difference(r["id"] for r in rows):
                ids = ",".join("?" for _ in missing)
                rows.extend(db.execute(f"SELECT *,0 AS similarity FROM memories WHERE state='active' AND id IN ({ids})",
                                       tuple(missing)))
            name = db.execute("SELECT * FROM memories WHERE slot='name' AND state='active'").fetchone()

        result = nlargest(limit, rows, key=score)
        if profile and name and len(result) < limit and not any(r["id"] == name["id"] for r in result):
            result.append(name)
        return [self._public(r) for r in result]
