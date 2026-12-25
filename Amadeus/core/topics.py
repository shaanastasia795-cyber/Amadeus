"""Filter context for an opening. Only the dialogue model invents new subjects."""

import re
from datetime import datetime
from difflib import SequenceMatcher
from unicodedata import normalize

from .events import follow_time, resolved_topic
from .memory import _OPT_OUT, _SECRET, _UNSURE, _features, _key
from .reflection import _blocked


_SENSITIVE = re.compile(
    r"别再?问|不想(?:提|聊|说)|不(?:要|用|许)再?(?:问|提|聊|说)|别再?(?:提|聊|说)|秘密|隐私|私密|"
    r"电话|手机号码?|用户名|账号|帐号|账户|微信|住址|住在|地址|证件|门牌|工资|薪水|收入|存款|欠款|负债|贷款|"
    r"医院|病|体检|复诊|就诊|手术|用药|怀孕|流产|抑郁|自残|自杀|去世|过世|丧事|葬礼|死亡|伤害|"
    r"性取向|性别|性骚扰|家暴|分手|失恋|离婚|创伤|霸凌|虐待|失业|裁员|"
    r"取消|改期|推迟|放弃|不去|不再参加|提醒我|打扰我|主动联系|主动交谈|私人|[@<>]|(?:\d[\s-]*){6,}|"
    r"secret|private|sensitive|do not (?:ask|mention|share)|パスワード|住所|話したくない", re.I)


def safe_topic(memory: dict, *, profile=False) -> bool:
    """Initiating contact warrants stricter checks than user-requested recall."""
    if memory.get("state", "active") != "active":
        return False
    if memory.get("kind") == "fact":
        slot = memory.get("slot") or ""
        if not profile or not (slot in {"major", "job"} or slot.startswith(("pet:", "taste:", "favorite:"))):
            return False
    elif memory.get("kind") not in {"goal", "episode", "preference", "relationship", "self"}:
        return False
    text = normalize("NFKC", memory.get("content") or "").strip()
    if not 2 <= len(text) <= 160 or _blocked(text) or _UNSURE.search(text) or resolved_topic(text):
        return False
    # A separately extracted clause may omit a request for privacy in the source.
    source = normalize("NFKC", memory.get("source_text") or "")
    return not (_SENSITIVE.search(text) or _SENSITIVE.search(source)
                or _SECRET.search(source) or _OPT_OUT.search(source))


def recent_context(messages, excluded):
    """Short excerpts only. Omit the response to a filtered turn as well."""
    dialogue, openers = [], []
    skip_reply = False
    for m in messages:
        text = normalize("NFKC", m["zh"]).strip()
        opening = m["origin"] in ("invited", "proactive")
        blocked = (not text or len(text) > 400 or m["id"] in excluded or _blocked(text)
                   or _SENSITIVE.search(text) or resolved_topic(text) or follow_time(text, m["created_at"]))
        if m["role"] == "user":
            skip_reply = bool(blocked)
        if blocked or (skip_reply and not opening):
            continue
        # Never forward raw session IDs, audio transcriptions in a second
        # language, or unrelated fields from the database.
        item = {k: m[k] for k in ("role", "origin", "created_at")}
        item["zh"] = text[:220]
        (openers if opening else dialogue).append(item)
    return sorted(dialogue[-6:] + openers[-3:], key=lambda m: m["created_at"])


def past_exchanges(rows, retired, now):
    """At most two completed exchanges, newest first on input, chronological on output."""
    picked = []
    for i, (answer, question) in enumerate(zip(rows, rows[1:])):
        if (question["role"] != "user" or question["origin"] not in ("keyboard", "mic")
                or answer["role"] != "assistant" or answer["origin"] != "chat"):
            continue
        # A transcript from two overlapping calls can contain user A, user B,
        # reply A, reply B. Do not attribute either reply to the wrong speaker.
        if ((i > 0 and rows[i-1]["role"] == "assistant")
                or (i+2 < len(rows) and rows[i+2]["role"] == "user")
                or (i+2 == len(rows) == 16)):
            continue
        if not now-30*86400 <= question["created_at"] <= answer["created_at"] < now-86400:
            continue
        if picked and picked[0][0] - question["created_at"] > 3600:
            break
        pair = []
        for row in (question, answer):
            text = normalize("NFKC", row["zh"]).strip()
            if (row["id"] in retired or not 1 <= len(text) <= 400
                    or _blocked(text) or _SENSITIVE.search(text)):
                break
            pair.append(text[:160] + ("…" if len(text) > 160 else ""))
        if len(pair) == 2:
            stamp = datetime.fromtimestamp(question["created_at"]).strftime("%Y-%m-%d %H:%M")
            picked.append((question["created_at"], f"〔{stamp}〕来电者「{pair[0]}」 红莉栖「{pair[1]}」"))
            if len(picked) == 2:
                break
    if not picked:
        return []
    return [dict(kind="summary", updated_at=picked[0][0],
                 content="本会话上次交谈节选　" + "\n".join(line for _, line in reversed(picked)))]


def select_memories(candidates, history, limit=6):
    """Prioritize related memories, then leave room for different perspectives."""
    recent = " ".join(m["zh"] for m in history if m["role"] == "user")
    words = {k for k in _features(recent) if len(k) > 1}

    def rank(m):
        matches = words.intersection(_features(m["content"]))
        return (min(4, len(matches)), m["importance"], min(5, m["reinforcements"]), m["updated_at"])

    chosen, rest, kinds = [], [], set()
    for item in sorted(candidates, key=rank, reverse=True):
        (rest if item["kind"] in kinds else chosen).append(item)
        kinds.add(item["kind"])
    return (chosen + rest)[:limit]


def repeated(zh, previous):
    """Reject near-verbatim replays without storing a second copy of a conversation."""
    line = _key(zh)[:400]
    return any(SequenceMatcher(None, line, _key(old)[:400], autojunk=False).ratio() >= .88
               for old in previous)


_EVENT = re.compile(r"(?:期末|期中|入学|资格)?考试|面试|答辩|演示|复试|比赛|汇报|演讲|交稿|出差|路演|备考|考研|高考")
_INTEREST = re.compile(r"(?:最喜欢|喜欢|最爱|偏爱|爱)(?:吃|喝|看|听|玩)?([\w· ]{1,16})[。！!]*$")
_PROJECT = re.compile(r"(?:在|准备|开始|打算|计划|想要?)((?:学|练|做|写|读|画|研究|调试|设计|开发)[\w· ]{1,14})[。！!]*$")


def memory_opening(memory: dict) -> str:
    """No model required. Avoid reading out a stored sentence or its old date."""
    if not safe_topic(memory):
        return ""
    text, kind = memory["content"].strip(), memory["kind"]
    if kind == "self":
        return "我想接着聊聊上次提过的那个想法，你有兴趣吗？"
    if event := _EVENT.search(text):
        if memory.get("follow_at"):
            return f"上次提到的{event[0]}，后来怎么样了？"
        return f"你提过{event[0]}的事，最近有什么新进展吗？"
    if kind == "preference":
        interest = _INTEREST.search(text)
        if interest and not re.search(r"不|讨厌|戒", text) and not re.search("[我你他她]", interest[1]):
            return f"说起{interest[1]}，你最喜欢它哪一点？"
        return "说到上次聊过的喜好，你最近有什么新发现吗？"
    if kind == "relationship":
        return "上次咱们聊的那件事，你后来还有什么想法吗？"
    if project := _PROJECT.search(text):
        return f"你之前说起过{project[1]}，最近进展怎么样？"
    if kind == "goal":
        return "我有点好奇，你之前提过的计划最近进展怎么样？"
    return "上次你说的那件事，后来还有下文吗？"
