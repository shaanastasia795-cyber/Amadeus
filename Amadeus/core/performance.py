"""Turn bilingual, tagged speech into ordered, immutable playback instructions."""
from .voice_style import resolve

_QUOTES = {"「":"」", "『":"』", "“":"”", "‘":"’", '"':'"', "《":"》", "（":"）", "(":")"}
_END = frozenset("。！？!?\n")


def sentences(text):
    """Do not cut a quotation in half and thereby turn it into direct speech."""
    stack, result, start = [], [], 0
    for i, char in enumerate(text):
        if stack and char == stack[-1]:
            stack.pop()
        elif char in _QUOTES:
            stack.append(_QUOTES[char])
        elif not stack and char in _END and (i+1 == len(text) or text[i+1] not in _END):
            part = text[start:i+1].strip()
            if part:
                result.append(part)
            start = i+1
    if text[start:].strip():
        result.append(text[start:].strip())
    return result


_POSES = {"angry": "crossed", "stern": "crossed", "dry": "sigh",
          "shy": "tie", "defend": "tie", "bright": "hip", "soft": "open",
          "sad": "open", "tears": "open"}


def express(target, affect):
    """Intensity and release can vary. The words still decide the voice and face."""
    style, mood = target["style"], target["emotion"]
    pose = _POSES.get(style) or {"surprised": "open", "curious": "hip"}.get(mood)
    strength = target["strength"]
    warmth = affect.get("warmth", .15)
    rapport = .45 * affect.get("familiarity", 0) + .35 * affect.get("trust", .32) + .2 * warmth
    affinity = max(0., min(1., (rapport - .142) / .858))
    irritation = affect.get("irritation", 0)
    carry = affect.get("intensity", 0) if affect.get("mood") == mood else 0
    linger = 0
    if strength:
        linger = 2.1 + strength * 1.4 + .6 * carry
        if mood in ("concerned", "happy", "shy"):
            strength *= 1 + affinity * .14
            linger += 1.15 * affinity
        elif mood in ("angry", "annoyed"):
            strength *= 1 + .14 * irritation - .05 * affinity
            linger += irritation * 1.3 - .45 * affinity
        if mood == "surprised":
            linger = .65
    return dict(target, pose=pose, strength=round(min(1, strength), 2), linger=round(min(6, linger), 2))


def plan(pairs, affect=None):
    """One cue per utterance. A worker length split inherits the whole line's intent."""
    cues = []
    for tag, zh, ja, *extra in pairs:
        japanese, chinese = sentences(ja), sentences(zh)
        aligned = len(chinese) == len(japanese)
        for i, sentence in enumerate(japanese):
            caption = chinese[i] if aligned else zh
            # Do not project the first Chinese sentence onto every Japanese sentence.
            hint = extra[0] if extra and i == 0 else ""
            target = resolve(sentence, caption if aligned or len(japanese)==1 else "", tag, hint)
            target = express(target, affect or {})
            for start in range(0, len(sentence), 350):
                cues.append(dict(zh=caption, ja=sentence[start:start+350], **target))
    return cues
