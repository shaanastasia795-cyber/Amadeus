"""Resolve a single spoken line once, before either audio or face is queued."""

import re
import unicodedata


# Conversation-level tags also control the avatar. A line can be more specific.
_DEFAULT = {
    "neutral": "calm", "curious": "calm", "surprised": "calm",
    "happy": "bright", "shy": "shy", "annoyed": "dry", "concerned": "soft",
    "angry": "angry", "sad": "sad",
}
MOODS = tuple(_DEFAULT)
# voice profile => final dialogue mood, facial target, normal intensity
_TARGETS = {
    "calm":   ("neutral",   "neutral", 0.0),
    "bright": ("happy",     "smile",   .82),
    "shy":    ("shy",       "blush",   .85),
    "defend": ("shy",       "blush",   .63),
    "angry":  ("angry",     "angry",   .93),
    "dry":    ("annoyed",   "doubt",   .50),
    "stern":  ("annoyed",   "angry",   .48),
    "soft":   ("concerned", "soft",    .60),
    "sad":    ("sad",       "sad",     .66),
    "tears":  ("sad",       "tears",   .82),
}
STYLES = frozenset(_TARGETS)
# Optional visual accents. A face cannot request a voice model or override
# an incompatible spoken intention. The ordinary portrait stays underneath.
FACES = {
    "smile": ({"happy"}, .84), "blush": ({"shy"}, .88),
    "angry": ({"angry", "annoyed"}, .84), "doubt": ({"curious", "annoyed"}, .71),
    "startle": ({"surprised"}, .92), "soft": ({"concerned"}, .75),
    "sad": ({"sad"}, .78), "tears": ({"sad"}, .85),
    "wink": ({"happy"}, .94), "stars": ({"happy", "curious", "surprised"}, .92),
    "sweat": ({"annoyed", "shy"}, .82),
}
_QUOTED = re.compile(r'「[^」]*(?:」|$)|『[^』]*(?:』|$)|“[^”]*(?:”|$)|‘[^’]*(?:’|$)|"[^"]*(?:"|$)|《[^》]*(?:》|$)')

# Match direct speech first. A denial can contain positive or distressed words.
_CUES = (
    ("defend", r"勘違いしないで|照れてなんか|泣いてなんか|"
               r"(?:別に|べつに|あんたのため|あなたのため|嬉しい|うれしい|心配して|好きな)"
               r"[^。!?]{0,34}(?:わけじゃない|訳じゃない|んじゃない|ないんだから|ないからね)"),
    ("angry", r"ふざけ(?:るな|んな|ないで)|いい加減にし(?:て|なさい|ろ)|"
              r"^(?:(?:私|わたし)(?:は|、|だって)?)?(?:今|もう|さすがに)?(?:本気で|本当に|かなり|すごく)?"
              r"(?:怒って(?:い)?る|腹が立つ|頭に(?:来た|きた)|許せない)(?:んだから|んだ|から|の)?(?:よ|わ|ね)?[。.!っ]*$|"
              r"決めるな[!っ]|"
              r"勝手に(?:決め|言わ|し)ないで|私の話も聞きなさい|"
              r"(?:うるさい|うるさっ|許さない|冗談じゃない|助手じゃない|助手って呼ぶな)[っ!]+"),
    ("tears", r"(?:涙が止まらない|涙が止まんない|泣き止めない|声が詰まって話せない)"
              r"(?:よ|の|んだ|わ|んだけど)?[。.!っ]*$"),
    ("shy", r"恥ずかしい(?:よ|わ|から|じゃない|でしょ)?[。.!っ]*$|"
            r"そんなに(?:近くで)?(?:見ないで|見つめないで)|照れるじゃない|"
            r"^(?:ちょ[、,.]+ちょっと|な[、,.]+なに|わ[、,.]+私|そ[、,.]+そんな|"
            r"う[、,.]+嬉|ま[、,.]+待|ち[、,.]+違|べ[、,.]+別)"),
    ("sad", r"もう会えない|誰もいないのね|取り残され(?:た|る)|"
            r"(?:寂しい|さびしい|悲しい|かなしい|切ない|つらい|辛い)"
            r"(?:な|の|よ|わ|ね|んだ|なあ|かも|よね)?[。.!っ]*$"),
    ("stern", r"よく聞いて|真面目に(?:聞いて|話して)|冗談を?言ってる場合じゃ|"
              r"もう後はない|危険(?:だ|よ|な|です)|絶対に(?:やめて|触らないで)"),
    ("dry", r"やれやれ|またその話|何回目だと思って|あのな[、,.]|"
            r"何度言えば|はいはい[。,.、]|呆れた|あきれた"),
    ("bright", r"やった[!ぁー]|大成功[だねよ!]|おめでとう|"
               r"(?:嬉しい|うれしい|楽しみ|楽しい)(?:ね|よ|な|わ|わね|なあ)?[。.!っ]*$"),
    ("soft", r"無理しないで|頑張らなくていい|心配しないで|大丈夫[?だよ]|"
             r"ゆっくり休んで|休もう|そばにい(?:て|る)|無事でよかった|おやすみ|お疲れさま|お疲れ様|ありがとう"),
)


_ZH_CUES = (
    ("defend", r"才不是为了你|别误会|才没(?:有)?(?:高兴|开心|害羞|脸红)"),
    ("angry", r"(?:不许|别|不要)(?:再)?(?:自作主张|擅自决定|胡闹了)|给我住口|"
              r"我(?:现在|这次|已经)?(?:真的|真要|很|非常|好|太|真)?(?:生气|火大|恼火|愤怒|气坏了)(?:了|啦|啊)?[。.!]*$"),
    ("sad", r"(?:我|心里)(?:有点|好|很|真的很)?(?:难过|伤心|寂寞)[了啊呢。!]*$"),
    ("stern", r"^听好了|认真听我说|绝对别碰"),
    ("dry", r"又是这个话题|要我说多少遍"),
    ("shy", r"别这样看我|我会害羞"),
    ("soft", r"你没事就好|别勉强自己|好好休息|我有点担心你"),
    ("bright", r"^太好了[!。]|我好开心|^恭喜你"),
)


def _direct(text):
    return re.sub(r"\s+", "", _QUOTED.sub("", unicodedata.normalize("NFKC", text)))


def _evidence(text, zh):
    line, sub = _direct(text), _direct(zh)
    # Explicit negation and contradictory translations must not activate a
    # strong expression just because the model supplied a confident label.
    if (re.search(r"怒って(?:い)?ない|怒ってなんかない|笑えない|(?:嬉|うれ|楽)しくない", line)
            or re.search(r"我(?:才)?没(?:有)?生气|笑不出来|一点(?:也|都)不(?:开心|高兴)", sub)):
        return "calm"
    japanese = next((style for style, pattern in _CUES if re.search(pattern, line)), None)
    chinese = next((style for style, pattern in _ZH_CUES if re.search(pattern, sub)), None)
    signals = {japanese, chinese}
    if "bright" in signals and signals.intersection({"angry","sad","tears","stern"}):
        return "calm"
    return japanese or chinese


def choose_style(text: str, emotion: str) -> str:
    """Compatibility for standalone speech calls, including explicit audition styles."""
    tag = emotion.strip().lower()
    if tag in STYLES and tag not in _DEFAULT:
        return tag
    return _evidence(text, "") or _DEFAULT.get(tag, "calm")


def _reaction(ja, zh):
    """Low-ambiguity reactions in the assistant's own unquoted dialogue."""
    line, sub = _direct(ja), _direct(zh)
    if re.search(r"^(?:えっ|ええっ|まさか|うそっ|本当なの)[?!、。]|^びっくりした", line) or re.search(
            r"^(?:诶|欸|咦|不会吧|居然真的|真的假的)[?!，。]|^(?:我)?(?:真|完全)?没想到(?:啊|呢|竟然|居然|[!。])", sub):
        return "surprised"
    if re.search(r"^(?:どうして|なぜ|どういうこと|どっち|それで|例えば)\?$", line) or re.search(
            r"^(?:为什么|怎么回事|然后|举个例子|哪一种|哪个|比如)(?:呢|啊|说说看)?\?$", sub):
        return "curious"
    if re.search(r"^(?:ふふっ?|よかったね|それはよかった)[、。!]|^思わず笑っちゃった", line) or re.search(
            r"^(?:噗嗤|嘿嘿|哈哈+|那就太好啦|这下放心了|我真替你高兴)[，。!]", sub):
        return "happy"
    if re.search(r"^(?:もう、)?(?:そんなに)?褒めないで|^照れ(?:る|ちゃう)", line) or re.search(
            r"^(?:别再夸我了|你这么夸我|我都有点不好意思了)", sub):
        return "shy"
    return "neutral"


def resolve(ja, zh, tag, face_hint=""):
    detected = _evidence(ja, zh)
    if detected is None and tag == "neutral":
        tag = _reaction(ja, zh)
    # Polite thanks can be joyful or bashful. Explicit care and conflicting
    # evidence still win over a model label.
    if detected == "soft" and tag in ("happy", "shy") and re.fullmatch(
            r"(?:どうも|本当に|うん、|あ、)?(?:ありがとう(?:ございます)?|おやすみ(?:なさい)?)(?:ね|よ)?[。.!…]*",
            _direct(ja)) and not any(re.search(p, _direct(zh)) for _, p in _ZH_CUES):
        detected = None
    style = detected or _DEFAULT.get(tag, "calm")
    mood, face, strength = _TARGETS[style]
    if not detected:
        if tag == "curious":
            mood, face, strength = tag, "doubt", .63
        elif tag == "surprised":
            mood, face, strength = tag, "startle", .86
        else:
            strength *= .88
    if face_hint in FACES:
        compatible, accent = FACES[face_hint]
        if mood in compatible and (face != "tears" or face_hint == "tears"):
            face, strength = face_hint, max(strength, accent)
    return dict(emotion=mood, style=style, face=face, strength=round(strength, 2))
