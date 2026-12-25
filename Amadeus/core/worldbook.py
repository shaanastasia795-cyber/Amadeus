"""Read only the project's curated book. Queries can select but never edit its text."""
from pathlib import Path
import re
import unicodedata


def _fold(s):
    return unicodedata.normalize("NFKC", s).casefold()


def _load():
    path = Path(__file__).with_name("worldbook.md")
    entries = []
    for block in path.read_text(encoding="utf-8-sig").split("\n## ")[1:]:
        heading, terms, body = block.strip().split("\n", 2)
        if not terms.startswith("> ") or not body.strip():
            raise ValueError("世界书条目格式有误 " + heading)
        keys = tuple(dict.fromkeys(_fold(t.strip()) for t in terms[2:].split("|") if t.strip()))
        entries.append((keys, f"【{heading}】{body.strip()}"))
    return entries


_BOOK = _load()
_BOUNDARIES = {
    k: re.compile(rf"(?<![a-z0-9_]){re.escape(k)}(?![a-z0-9_])")
    for keys, _ in _BOOK for k in keys if k.isascii()
}
_BOUNDARIES.update({
    "考过了": re.compile(r"(?<!思)考过了"),
    "通过了": re.compile(r"(?<!沟)通过了"),
    "录取": re.compile(r"(?<![未没])(?<![未没]被)(?<!没有)(?<!没有被)录取"),
    "合格": re.compile(r"(?<![不未])合格"),
})
_FOLLOWUP = re.compile(r"^(?:那|然后|后来|为什么|所以呢|她|他|这件事|还有呢|说下去|继续|再说说|どうして|それで|その後|彼女|彼は)")


def _hits(keys, text):
    return [k for k in keys if k in text and (k not in _BOUNDARIES or _BOUNDARIES[k].search(text))]


def select(text, history, memories, proactive):
    """Prioritize this question. Only short follow-ups inherit the last topic."""
    current = _fold(text.strip())
    context = ""
    if proactive:
        # Trigger persona details from what they actually talked about. A previous
        # opening is a negative example, not evidence of a shared interest.
        current = _fold(" ".join(m.get("zh","")[:220] for m in history[-9:]
                        if m.get("role") == "user"))
        context = " ".join(m.get("content","")[:160] for m in memories[:6])
    elif len(current) <= 24 and _FOLLOWUP.match(current):
        context = " ".join(m.get("zh","")[:460] for m in history[-2:])
    context = _fold(context)
    ranked = []
    for keys, entry in _BOOK:
        direct = _hits(keys, current)
        hits = direct or _hits(keys, context)
        if hits:
            ranked.append(((bool(direct), len(hits), max(map(len, hits))), entry))
    ranked.sort(key=lambda row: row[0], reverse=True)
    selected = []
    remaining = 1500
    for _, entry in ranked:
        if len(entry) <= remaining:
            selected.append(entry)
            remaining -= len(entry)+1
        if len(selected) == 4:
            break
    return "\n".join(selected)
