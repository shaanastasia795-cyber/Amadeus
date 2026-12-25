"""Short-lived mood, slower relationship changes and bounded conversational hints."""
import math
import re

from .voice_style import MOODS

BASELINE = dict(mood="neutral", intensity=0., trust=.32, familiarity=0., irritation=0.,
                warmth=.15, updated=0.)

# Time constants in seconds. A startle is shorter than a disagreement or concern.
_DECAY = dict(neutral=1, surprised=9, shy=44, curious=45, happy=76, annoyed=80,
              angry=105, sad=125, concerned=150)
_FEELING = dict(surprised="还有一点意外", shy="仍有些难为情", curious="还惦记着刚才的疑问",
                happy="心情还不错", annoyed="还略有不满", angry="火气还没完全消退",
                sad="心里仍有些低落", concerned="还有些放心不下")
_QUOTES = re.compile(r'“[^”]*(?:”|$)|「[^」]*(?:」|$)|『[^』]*(?:』|$)|"[^"]*(?:"|$)')
_INSULT = re.compile(r"(?:^|[，。！、\s]|你(?:真是|就是|是|这个|个)?|红莉栖(?:你)?(?:是|这个)?)"
                     r"(?:白痴|笨蛋|蠢货|闭嘴|滚开)(?=$|[啊呀吧了，。！!?？、\s])|^(?:我(?:真|很|好)?)?讨厌你[！!。]*$")


def clamp(value):
    return round(max(0., min(1., value)), 5)


def adjust(prev, now, text=""):
    """A read never renews a feeling. Only direct input or a finished reply changes it."""
    v = BASELINE | prev
    dt = max(0, now - v["updated"])
    mood = v["mood"] if v["mood"] in MOODS else "neutral"
    # Pre-0.5.4 profiles had a mood and timestamp but no intensity.
    intensity = prev.get("intensity", .5) * math.exp(-dt / _DECAY[mood])
    v["updated"] = now
    v["irritation"] *= math.exp(-dt / 600)
    v["warmth"] = .15 + (v["warmth"] - .15) * math.exp(-dt / 3600)
    if text:
        v["familiarity"] += .014 * (1 - v["familiarity"])
        direct = _QUOTES.sub("", text).strip()
        if _INSULT.search(direct) and not re.search("没说|没叫|不是|没让|不要说", direct):
            v["irritation"] += .45
            v["trust"] -= .025
            mood, intensity = "annoyed", min(.9, .38 + .45 * v["irritation"])
        elif re.search("难受|失眠|生病|没考好|难过|压力|焦虑|很累|不开心", direct):
            mood, intensity = "concerned", .62
            v["warmth"] += .04
        elif re.search("抱歉|对不起|谢谢|多亏|辛苦了", direct):
            apology = re.search("抱歉|对不起", direct)
            mood, intensity = "happy", .19 if apology else .43
            v["irritation"] *= .22
            v["trust"] += .014
            v["warmth"] += .12
        elif re.search("(?<!不)(?:可爱|喜欢你|漂亮|脸红|好看)", direct):
            mood, intensity = "shy", .52
            v["warmth"] += .07
        elif re.search("成功了|考过了|太好了|好开心|很开心", direct):
            mood, intensity = "happy", .68
            v["warmth"] += .08
        elif re.search("实验|为什么|假如|理论|如果|[?？]|怎么", direct):
            mood, intensity = "curious", .37
        else:
            intensity *= .62
    if intensity < .08 or mood == "neutral" or dt >= 600 and not text:
        mood, intensity = "neutral", 0.
    v.update(mood=mood, intensity=intensity)
    for k in ("trust", "warmth", "irritation", "familiarity", "intensity"):
        v[k] = clamp(v[k])
    return v


def after_reply(state, emotion, strength):
    """Explicit dialogue wins. A neutral response lets a previous feeling subside."""
    v = dict(state)
    if emotion == "neutral":
        v["intensity"] = clamp(v["intensity"] * .35)
        if v["intensity"] < .08:
            v.update(mood="neutral", intensity=0.)
    else:
        v.update(mood=emotion, intensity=clamp(strength))
    return v


def direction(state):
    """Give the model a small, human-readable cue. Don't infer a romantic relationship."""
    if state.get("trust", .32) < .23:
        relation = "有些戒备，直接讲清界限，仍认真回应。"
    elif state.get("familiarity", 0) >= .52 and state.get("trust", .32) >= .43:
        relation = "彼此已经熟悉，可以接住旧梗，关心时少些客套。只沿用确实记得的细节。"
    elif state.get("familiarity", 0) >= .2:
        relation = "交谈渐渐自在，少些客套，留意对方的反应。"
    else:
        relation = "措辞礼貌利落，不预设亲昵称呼。"
    mood = _FEELING.get(state.get("mood"))
    if mood and state.get("intensity", 0) >= .08:
        relation += f"此刻{mood}，" + ("只让它在开头轻轻带过。" if state["intensity"] < .34 else "开口时可以流露一点。")
    elif state.get("irritation", 0) > .45:
        relation += "还不太想开玩笑，语气克制一些。"
    if state.get("warmth", .15) > .5:
        relation += "愿意主动表达欣慰或关心。"
    return relation + "以对方最新的话为准，遇到道歉、转折或新的处境可以立刻改变语气。"


def _recent_patterns(history):
    """Only return fixed advice. Never promote an old phrase to a system instruction."""
    lines = [m["zh"] for m in history[-16:] if m.get("role") == "assistant" and m.get("zh")]
    if len(lines) < 2:
        return ""
    last = [_QUOTES.sub("", line[:460]).strip() for line in lines[-2:]]
    cue = ""
    if all(re.search(r"[？?吗呢么][。！!…]*$", line) for line in last):
        cue = "你已连续两次用问题收尾，这次先给出自己的反应，除非对方想被提问，否则用陈述句收住。"
    left, right = [re.sub(r"\W", "", line)[:2] for line in last]
    if len(left) == 2 and left == right:
        cue += "之前两次开头相似，这次换个起句。"
    return cue


_LENGTH_REQUEST = re.compile(
    r"(?P<negative>不用|不要|不必|别|不需要)?(?:再|太|那么)?"
    r"(?:(?P<short>长话短说|简[单短洁](?:一?点|说|讲)|一句话(?:说|讲|概括)|手短に)"
    r"|详细(?:一?点|解释|讲|说|说明)|展开(?:说|讲)|詳しく)")


def cadence(state, prefs, text, history, proactive):
    """One-turn guidance. A current request can override the saved defaults locally."""
    direct = "" if proactive else _QUOTES.sub("", text).strip()
    listening = re.search(r"只想(?:倾诉|吐槽|说说)|只要听|听我说就好|别给(?:我)?建议|聞いてほしい", direct)
    farewell = re.search(r"(?:^|[，。！\s])(?:晚安|先这样|回头聊|再见|我先睡了|おやすみ)[啦了啊吧。！!…\s]*$", direct)
    length = prefs.get("reply_length")
    # A speaker can correct themselves before submitting the message.
    for request in _LENGTH_REQUEST.finditer(direct):
        short = bool(request["short"])
        if request["negative"]:
            short = not short
        length = "short" if short else "detailed"

    cues = []
    if proactive:
        cues.append("开场只用一组双语，给对方留出接话的空间。")
    elif farewell:
        cues.append("对方在道别，简短回应，自然收住，不另起话题。")
    elif listening:
        cues.append("这次先听，回应对方最在意的那一点，不分析、不追问。")
    elif length == "short":
        cues.append("通常用一两句说到重点，保留必要的条件。")
    elif length == "detailed":
        cues.append("需要解释时先给结论，再用具体例子讲清关键步骤，闲聊仍然自然简短。")

    serious = (listening or farewell or state.get("mood") in ("concerned", "sad", "angry")
               or state.get("trust", .32) < .23 or state.get("irritation", 0) > .45
               or re.search(r"(?:别|不要|不想|少)再?(?:开玩笑|逗我|调侃|吐槽)|认真点|说正经的", direct))
    if serious:
        cues.append("这次认真回应，放下玩笑和挖苦。")
    elif prefs.get("banter") == "less":
        cues.append("少用调侃，坦率表达自己的判断和关心。")
    elif prefs.get("banter") == "more":
        cues.append("气氛轻松时可以多一点打趣，拿说法里的小漏洞开玩笑，避开对方的痛处。")

    if re.search(r"(?:不要|别|不用)再?(?:追问|问我|问了|反问)", direct):
        cues.append("这次不再追问。")
    elif prefs.get("questions") == "less":
        cues.append("少追问，除非有必要澄清或对方主动请你提问，否则分享自己的看法就好。")
    return "".join(cues) + _recent_patterns(history)
