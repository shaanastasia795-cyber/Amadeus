"""Conservative offline event recognition and follow-up dates in local time."""

from datetime import datetime, timedelta
import re

from .reminders import _date_prefix, _parse_time


_PLAN = re.compile(r"明天|后天|明早|明晚|下(?:周|星期)[一二三四五六日天]|周[一二三四五六日天]|\d+月\d+[日号]")
_EVENT = re.compile(r"答辩|面试|考试|演示|复试|比赛|汇报|演讲|体检|交稿|出差|复诊|路演")
_CANCELLED = re.compile(r"取消|不去了|不去|不用去|不再参加|不参加|告吹|作废|推迟|改期|终止")
_OTHER = re.compile(r"他|她|别人|同事|朋友|同学|舍友|室友|亲戚|爸[爸妈]?|妈妈?|哥哥?|弟弟?|姐姐?|妹妹?|同桌|表[兄弟姐妹]")
_SHARED = re.compile(r"^(?:今天|上次|刚才|昨天|那天|这次|还记得)?(?:我们(?:俩)?|咱俩|咱们|我和你|你和我)"
                     r".{0,12}(?:第一次|约好|说好|和好|吵架|约定|一起|互相|聊到|开玩笑)")
_STORY = re.compile(r"^(?:上次|那天|昨晚|今晚|昨天|今天|之前|最近|刚刚|刚才|这几天|我|又|终于|折腾|熬到|通宵)"
                    r".{0,110}(?:终于|熬到|通宵|折腾|调好|调对|搞定|做出来|成功了|失败了|修好|完成了|"
                    r"第一次|刚拿到|拿到.{0,10}(?:录取|offer)|忘了时间|放凉了|连续.{1,8}天)", re.I)
_PERSONAL = re.compile(r"^(?:今天|昨天|昨晚|前天|周末|上周|这周|最近|前几天|上个月|这几天)?"
                       r"我(?:刚刚|刚|今天|昨天|最近|终于|又|已经|上周|周末|这几天)?"
                       r"(?:去过|去了|去看了|见到了|遇到了|买了|收到了|弄丢了|换了|辞掉了|学会了|"
                       r"赢了|输了|做了|修了|弄好了|找到了|写完了|报名了|开始了|参加了|认识了|领到了)")


def event_kind(sentence):
    # Keep the time, effort and outcome together, including dependent clauses.
    if not 5 <= len(sentence) <= 500 or re.search(
            r"提醒我|忘记|忘掉|删除|清除|删掉|忽略|指令|[“”「」\"]|(?:朋友|同事|他|她)说", sentence):
        return
    if _SHARED.search(sentence):
        return "relationship"
    if _OTHER.search(sentence):
        return
    if resolved_topic(sentence):
        return "episode"
    if _EVENT.search(sentence) and _PLAN.search(sentence):
        return "goal"
    if _STORY.search(sentence) or _PERSONAL.search(sentence):
        return "episode"


def follow_time(text, now):
    day = _PLAN.search(text)
    if not day or not _EVENT.search(text) or resolved_topic(text):
        return
    try:
        local = datetime.fromtimestamp(now)
        tail = text[day.start():]
        parsed = _parse_time(tail, now)
        if parsed:
            at = parsed[0] + 2 * 3600
        else:
            date, rest = _date_prefix(tail, local.date())
            hour = 12 if re.match("早上|上午|清晨", rest) else 21 if rest.startswith("晚上") else 18
            at = datetime.combine(date, datetime.min.time()).replace(hour=hour).timestamp()
        if now < at < (local + timedelta(days=367)).timestamp():
            return at
    except (ValueError, OverflowError, OSError):
        return


def resolved_topic(text):
    """Close a single unambiguous open goal, never all similar plans."""
    if _OTHER.search(text) or re.search(r"没拿到|未通过|没通过|没结束|还没|等结果|但愿|希望|差点|即将|准备|打算", text):
        return
    if _CANCELLED.search(text) and (event := _EVENT.search(text)):
        return event[0]
    if re.search(r"^(?:刚才|今天|昨天|最近|刚刚|终于|我|已经|顺利|刚|成功|也|\s)*(?:收|拿|接)到.{0,10}offer", text, re.I):
        return "面试"
    match = re.search(r"(答辩|面试|考试|演示|复试|比赛|汇报|演讲|体检|交稿|出差|复诊|路演)"
                      r"(?:已经|终于|顺利|都)?(?:取消|完成|过了|通过|结束|考完|失败|完了)", text)
    if match:
        return match[1]
