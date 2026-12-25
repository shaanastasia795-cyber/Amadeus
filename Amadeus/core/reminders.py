"""Parse one-shot, explicit Chinese reminders. All calendar times are local."""

from __future__ import annotations

import re
import time
import unicodedata
from datetime import date, datetime, timedelta


_NUM = r"[0-9〇零一二两三四五六七八九十百千]{1,6}"
_DIGITS = str.maketrans("〇零一二两三四五六七八九", "001223456789")
_DURATION = re.compile(
    rf"(?P<count>\d{{1,4}}\.\d{{1,3}}|{_NUM}|半)\s*个?\s*(?P<half>半)?"
    r"(?P<unit>周|星期|天|小时|钟头|刻钟|分钟?|秒钟?)\s*")
_SECONDS = {"周": 604800, "星期": 604800, "天": 86400, "小时": 3600, "钟头": 3600,
            "刻钟": 900, "分钟": 60, "分": 60, "秒": 1, "秒钟": 1}
_CALENDAR = re.compile(
    rf"(?:(?P<year>{_NUM})\s*年\s*)?(?P<month>{_NUM})\s*月\s*(?P<day>{_NUM})\s*[日号]"
    r"|(?P<iso_year>\d{4})[-/](?P<iso_month>\d{1,2})[-/](?P<iso_day>\d{1,2})T?")
_DAY = re.compile(rf"(?P<named>今天|明天|后天|大后天|昨天|前天)|(?P<days>{_NUM})\s*天(?:以|之)?后")
_WEEK = re.compile(r"(?P<week>本|这|下|下下|上)?(?:周|星期|礼拜)(?P<weekday>[一二三四五六日天1-7])")
_CLOCK = re.compile(
    r"(?P<period>凌晨|清晨|早上|早晨|上午|中午|下午|傍晚|晚上|夜里|深夜)?\s*"
    rf"(?P<hour>{_NUM})\s*(?::\s*(?P<mm>\d{{1,2}})(?::(?P<ss>\d{{1,2}}))?"
    rf"|[点时](?:钟|(?P<part>半|一刻|三刻)|\s*(?P<minutes>{_NUM})\s*分?(?:(?P<seconds>{_NUM})秒)?)?)")
_SKIP = re.compile(r"[?？]|(?:吗|呢|么|好不好|行不行|算了|不用了|取消吧|取消掉)[。.!！]*$|假如|假设|如果|比如|举例|"
                   r"能不能|会不会|能否|是否可以|可不可以|不要提醒|别提醒|不用提醒|取消提醒|[“”「」『』\"]")
_PREFIX = re.compile(r"^(?:(?:请你?|帮我|麻烦你?|你|别忘了|记得|准时|我?想请你|我?想让你|在|于|到|再(?=过))\s*)+")
_MISSING = "请告诉我具体时间，例如「十分钟后提醒我喝水」或「提醒我明早八点起床」。"
_INVALID = "这个日期或时间不正确，请检查年月日、小时和分钟。"


def _number(text: str | None) -> int:
    """Translate both digit strings (二〇二七) and place values (二十七)."""
    if not text:
        return 0
    digits = text.translate(_DIGITS)
    if digits.isdigit():
        return int(digits)
    result = 0
    for symbol, unit in (("千", 1000), ("百", 100), ("十", 10)):
        if symbol in digits:
            head, digits = digits.split(symbol, 1)
            head = head.lstrip("0") or "1"
            if len(head) != 1 or not head.isdigit():
                raise ValueError(_INVALID)
            result += int(head) * unit
    digits = digits.lstrip("0") or "0"
    if len(digits) != 1 or not digits.isdigit():
        raise ValueError(_INVALID)
    return result + int(digits)


def _relative(text: str, now: float) -> tuple[float, str] | None:
    skip = text.startswith("过")
    rest = text[1:].lstrip() if skip else text
    total = 0.0
    matched = False
    while part := _DURATION.match(rest):
        matched = True
        raw = part["count"]
        count = float(raw) if "." in raw else (0.5 if raw == "半" else _number(raw))
        if part["half"]:
            count += 0.5
        total += count * _SECONDS[part["unit"]]
        rest = rest[part.end():]
    if not matched:
        return None
    if suffix := re.match(r"(?:以后|之后|后)", rest):
        rest = rest[suffix.end():]
    elif not skip:
        return None
    return now + total, rest


def _date_prefix(text: str, today: date) -> tuple[date, str]:
    if abbr := re.match(r"([今明后])([早晚晨])", text):
        period = "晚上" if abbr[2] == "晚" else "早上"
        text = abbr[1] + "天" + period + text[2:]
    if m := _CALENDAR.match(text):
        year = m["year"] or m["iso_year"] or str(today.year)
        day = date(_number(year), _number(m["month"] or m["iso_month"]), _number(m["day"] or m["iso_day"]))
    elif m := _DAY.match(text):
        offsets = {"前天": -2, "昨天": -1, "今天": 0, "明天": 1, "后天": 2, "大后天": 3}
        day = today + timedelta(days=offsets[m["named"]] if m["named"] else _number(m["days"]))
    elif m := _WEEK.match(text):
        weekday = 7 if m["weekday"] in ("日", "天") else _number(m["weekday"])
        delta = weekday - today.isoweekday()
        weeks = {"上": -1, "本": 0, "这": 0, "下": 1, "下下": 2, None: int(delta < 0)}
        day = today + timedelta(days=delta + weeks[m["week"]] * 7)
    else:
        return today, text
    return day, text[m.end():].lstrip(" ,")


def _parse_time(text: str, now: float) -> tuple[float, str] | None:
    text = text.lstrip(" 在于")
    if text.startswith("再过"):
        text = text[1:]
    if text.startswith(("每", "隔", "工作日", "周末")):
        raise ValueError("目前只能设置单次提醒，请指定一个具体的日期和时间。")
    try:
        today = datetime.fromtimestamp(now).date()
        day, rest = _date_prefix(text, today)
        m = _CLOCK.match(rest)
        if not m:
            return _relative(text, now)
        hour = _number(m["hour"])
        minute = _number(m["mm"] or m["minutes"])
        if m["part"]:
            minute = {"半": 30, "一刻": 15, "三刻": 45}[m["part"]]
        second = _number(m["ss"] or m["seconds"])
        if m["period"] in ("下午", "傍晚", "晚上", "夜里", "深夜"):
            if hour == 12 and m["period"] in ("晚上", "夜里", "深夜"):
                day += timedelta(days=1)
                hour = 0
            elif 0 < hour < 12:
                hour += 12
        elif m["period"] == "中午" and 1 <= hour <= 3:
            hour += 12
        elif m["period"] == "凌晨" and hour == 12:
            hour = 0
        elif m["period"] and hour > 12:
            raise ValueError(_INVALID)
        clock = datetime(day.year, day.month, day.day, hour, minute, second)
        when = clock.timestamp()
        if datetime.fromtimestamp(when) != clock:
            raise ValueError(_INVALID)
        return when, rest[m.end():]
    except (ValueError, OSError, OverflowError) as exc:
        raise ValueError(_INVALID) from exc


def parse_reminder(text: str, now: float | None = None) -> tuple[str, float] | None:
    """Return (title, Unix seconds), None for non-requests, or a displayable error.

    A clock alone means today. Never silently roll past clock times to tomorrow.
    """
    plain = unicodedata.normalize("NFKC", text).strip()
    match = re.fullmatch(r"([^\n]*?)提醒我(?!们)(.*)", plain)
    if not match or _SKIP.search(plain):
        return None
    before = _PREFIX.sub("", match[1].strip(" ,"))
    after = match[2].strip(" ,:。.!;")
    if before and not re.match(rf"^(?:{_NUM}|半|过|今|明|后|大后|昨|前天|本|这|下|上|周|星期|礼拜|"
                               r"凌晨|清晨|早|中午|傍晚|晚上|夜里|深夜|每|隔|工作日)", before):
        return None
    if re.search(r"不要|不用|别再|别$|取消|撤销|删除|不必|不需要|停止|怎么|为什么|如何|可以|每次|总是", before):
        return None
    if re.search(r"的提醒.*(?:取消|撤销|删掉)|(?:取消|撤销|删掉)(?:这条|这个)提醒", after):
        return None
    if "提醒我" in after:
        raise ValueError("请一次设置一条提醒。")
    now = time.time() if now is None else now
    parsed = _parse_time(before or after, now)
    if not parsed and not before and "," in after:
        title, suffix = after.rsplit(",", 1)
        parsed = _parse_time(suffix.strip(), now)
        if parsed:
            before, after = suffix, title
    if not parsed:
        raise ValueError(_MISSING)
    when, remaining = parsed
    if before and remaining.strip(" ,") not in ("", "再", "的时候", "准时", "记得", "一定要"):
        raise ValueError("时间不够明确，请只指定一个提醒时间。")
    if not before and re.match(rf"\s*(?:[-~至到]\s*{_NUM}[:点时]|\d|:\d)", remaining):
        raise ValueError("请指定一个准确的时刻。")
    title = (after if before else remaining).strip(" ,:。.!;")
    if not title:
        raise ValueError("要提醒你做什么？请在时间后面补上内容。")
    if when <= now:
        raise ValueError("这个时间已经过去了，请选择一个未来的时间。")
    return title, float(when)
