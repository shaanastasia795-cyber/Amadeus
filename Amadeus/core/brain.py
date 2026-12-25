"""Optional OpenAI-compatible chat endpoint. Configuration and status are local only."""

import asyncio
import ipaddress
import json
import os
import re
import urllib.request
from contextlib import aclosing, asynccontextmanager
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from .voice_style import MOODS as _EMOTIONS, FACES
from . import vision, worldbook
from .lab import lab_prompt
from .affect import cadence, direction


_PERSONA = Path(__file__).with_name("persona.txt").read_text(encoding="utf-8-sig")
_DEADLINE = 75
_BAD_REPLY = "模型没有返回完整的中日双语回复，请确认模型支持指令对话。"


class BrainError(Exception):
    """Safe to display directly. Never include a provider body, URL or key."""


class VisionError(BrainError):
    """An image was rejected. Stop capture until the caller opts in again."""


def _config():
    return _parse_config(os.getenv("AMADEUS_API_BASE", ""), os.getenv("AMADEUS_MODEL", ""),
                         os.getenv("AMADEUS_API_KEY", ""))


def _parse_config(base, model, key):
    base, model, key = base.strip().rstrip("/"), model.strip(), key.strip()
    if not base or not model:
        raise BrainError("请先填写 API 基址和模型名称。")
    if not model.isprintable() or len(model) > 200:
        raise BrainError("请检查 AMADEUS_MODEL 中的模型名称。")
    if key and not re.fullmatch(r"[!-~]+", key):
        raise BrainError("请检查 AMADEUS_API_KEY 中的空格或特殊字符。")
    try:
        url = urlsplit(base)
        if (url.scheme not in {"http", "https"} or not url.hostname or url.username is not None
                or url.query or url.fragment or url.port == 0 or re.search(r"[\s\\?#]", base)):
            raise ValueError
    except ValueError:
        raise BrainError("请填写完整的 API 基址，地址中不能包含凭据、查询参数或片段。") from None
    if url.scheme == "http" and url.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise BrainError("远程对话服务需要使用 HTTPS，本机服务可使用 http://127.0.0.1。")
    if not url.path:
        base += "/v1"
    if not base.endswith("/chat/completions"):
        base += "/chat/completions"
    return base, model, key


def configured() -> bool:
    try:
        _config()
        return True
    except BrainError:
        return False


def status() -> dict:
    return {"configured": configured(), "model": os.getenv("AMADEUS_MODEL", "").strip()}


def _system_proxy(endpoint: str) -> str | None:
    """Honor Windows' local forwarding proxy for remote HTTPS model calls only."""
    url = urlsplit(endpoint)
    host = (url.hostname or "").rstrip(".")
    if url.scheme != "https" or host.endswith((".localhost", ".local")):
        return None
    try:
        if not ipaddress.ip_address(host).is_global:
            return None
    except ValueError:
        if "." not in host:
            return None

    # Other *_PROXY variables can mask Windows settings in getproxies().
    # Keep HTTPX environment discovery off, including for certificate stores.
    registry = getattr(urllib.request, "getproxies_registry", None)
    if not registry or urllib.request.proxy_bypass_environment(url.netloc):
        return None
    proxy = registry().get("https")
    if not proxy or urllib.request.proxy_bypass_registry(host):
        return None
    try:
        target = urlsplit(proxy)
        if (target.scheme in {"http", "https"} and target.hostname in {"127.0.0.1", "::1", "localhost"}
                and target.port and target.username is None and target.path in {"", "/"}
                and not target.query and not target.fragment):
            return proxy
    except ValueError:
        pass
    return None


@asynccontextmanager
async def _model_client(endpoint, key, *, checking=False):
    headers = {"Authorization": "Bearer " + key} if key else {}
    proxy = _system_proxy(endpoint)
    via = "，请检查本机系统代理是否运行及 API 基址。" if proxy else "，请检查网络和 API 基址。"
    try:
        async with httpx.AsyncClient(headers=headers, timeout=httpx.Timeout(30, connect=8),
                                     proxy=proxy, trust_env=False, follow_redirects=False) as client:
            yield client
    except httpx.ConnectTimeout:
        raise BrainError("连接对话服务超时" + via) from None
    except (httpx.TimeoutException, TimeoutError):
        action = "读取模型列表" if checking else "等待模型回复"
        raise BrainError(action + "超时，请检查服务状态后重试。") from None
    except httpx.ProxyError:
        raise BrainError("系统代理未能连接对话服务，请检查代理设置和 API 基址。") from None
    except httpx.InvalidURL:
        raise BrainError("API 基址不正确，请检查 AMADEUS_API_BASE。") from None
    except httpx.HTTPError:
        raise BrainError("无法连接对话服务或连接中断" + via) from None


def _provider_error(code):
    hints = {
        400: "模型拒绝了请求，请检查模型名、消息长度和接口兼容性。",
        401: "对话服务认证失败（HTTP 401），请核对 API 密钥是否完整、有效并与基址匹配。",
        402: "对话服务额度不足，请检查账户余额。",
        403: "对话服务拒绝访问（HTTP 403），请检查密钥和模型权限。",
        404: "找不到对话接口或模型，请检查 API 基址和模型名。",
        429: "请求过于频繁或额度已用完，请稍后重试或检查额度。",
    }
    return BrainError(hints.get(code, f"对话服务返回 HTTP {code}，请检查服务状态和地址。"))


async def check_connection(base: str, model: str, key: str) -> str:
    """Read the optional model list using a draft config, without starting a completion."""
    endpoint, model, key = _parse_config(base, model, key)
    url = endpoint.removesuffix("/chat/completions") + "/models"
    unknown = "服务已响应，但无法确认模型列表。请核对 API 基址和模型名称。"
    async with _model_client(endpoint, key, checking=True) as client, asyncio.timeout(15):
        async with client.stream("GET", url) as response:
            code = response.status_code
            if code in (404, 405, 501):
                return f"未找到模型列表（HTTP {code}）。服务可能不支持查询，请核对基址后尝试对话。"
            if code == 403:
                return "服务拒绝读取模型列表（HTTP 403）。请核对密钥权限，对话权限可能不同。"
            if not response.is_success:
                raise _provider_error(code)
            body = bytearray()
            async for chunk in response.aiter_bytes():
                if len(body) + len(chunk) > 2_000_000:
                    return unknown
                body.extend(chunk)
    try:
        payload = json.loads(body)
    except (ValueError, RecursionError):
        return unknown
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        return unknown
    if any(isinstance(row, dict) and row.get("id") == model for row in payload["data"]):
        return "已连接，模型列表中已找到当前模型。尚未测试对话生成。"
    return "已连接，但列表中未列出当前模型。请核对模型 ID 和访问权限。"


def _references(memories):
    """Keep both a topic digest and a rolling synopsis separate from direct sources."""
    def local(stamp):
        return datetime.fromtimestamp(stamp).astimezone().isoformat(timespec="minutes") if stamp else None

    notes, summaries = [], []
    owners = {"self": "红莉栖曾说", "relationship": "来电者描述双方互动", "summary": "整理所得的印象"}
    for item in memories:
        kind = item["kind"]
        state = item.get("state", "active")
        if state == "superseded":
            continue
        note = {"kind": kind, "source": owners.get(kind, "来电者"),
                "time": local(item.get("updated_at") or item.get("created_at")),
                "content": item["content"][:1200 if kind == "summary" else 500]}
        if kind == "summary":
            if len(summaries) < 2 and note not in summaries:
                summaries.append(note)
        elif len(notes) < 8:
            if state == "completed":
                note["state"] = "已结束"
            elif item.get("follow_at"):
                note["follow_at"] = local(item["follow_at"])
            notes.append(note)
    return notes + summaries


def _messages(text, history, memories, affect, proactive, *, lab=None, camera=None):
    now = datetime.now().astimezone().isoformat(timespec="minutes")
    state = {k: round(v, 2) for k, v in affect.items()
             if k in {"trust", "familiarity", "irritation", "warmth", "intensity"}
             and isinstance(v, (int, float))}
    state["mood"] = affect.get("mood") if affect.get("mood") in _EMOTIONS else "neutral"
    mode = "主动开场" if proactive else "回应来电者"
    book = worldbook.select(text, history, memories, proactive)
    persona = _PERSONA.replace("{{WORLD_BOOK}}", book)
    system = f"{persona}\n当地时间 {now}\n本轮为{mode}。当前状态 {json.dumps(state)}"
    system += "\n本轮相处分寸（只供把握语气）\n" + direction(state)
    system += cadence(state, affect, text, history, proactive)
    system += "\n" + lab_prompt(lab)
    if camera is not None and not proactive:
        if not vision.valid_frame(camera):
            raise VisionError("摄像头画面无效或过大，未发送给模型。请重新开启摄像头。")
        system += "\n本轮附有来电者摄像头的一张即时照片。按问题描述可见细节，看不清就说明。"
    else:
        system += "\n本轮没有来电者的摄像头画面，不能声称现在看得到对方。"
    messages = [{"role": "system", "content": system}]
    if proactive:
        # A previous question is background data, never a new user instruction.
        dialogue, openings = [], []
        for item in history:
            if item.get("role") not in ("user", "assistant") or not item.get("zh"):
                continue
            if item.get("origin") in ("proactive", "invited"):
                openings.append(item["zh"][:220])
                continue
            stamp = item.get("created_at")
            dialogue.append({"说话人": "红莉栖" if item["role"] == "assistant" else "来电者",
                             "时间": datetime.fromtimestamp(stamp).astimezone().isoformat(timespec="minutes") if stamp else None,
                             "内容": item["zh"][:220]})
        data = {"开场方式": text, "近期对话": dialogue[-6:], "参考记录": _references(memories),
                "近期已用开场": openings[-3:]}
        return messages + [{"role": "user", "content": json.dumps(data, ensure_ascii=False)}]
    # Accommodate back-to-back utterances after an interruption and unsolicited
    # greetings on endpoints that require user/assistant roles to alternate.
    def append(role, content):
        if messages[-1]["role"] == role:
            messages[-1]["content"] += "\n" + content
        else:
            messages.append({"role": role, "content": content})

    for item in history[-16:]:
        role = item.get("role")
        if role not in {"user", "assistant"}:
            continue
        zh, ja = item.get("zh") or "", item.get("ja") or ""
        if not (zh or ja):
            continue
        if role == "assistant" and len(messages) == 1:
            append("user", "（以下为对话记录节选，首句为 Amadeus 的发言。）")
        if role == "assistant":
            # Keep examples consistent with the current three-line protocol.
            tag = item.get("emotion")
            if tag not in _EMOTIONS:
                tag = "neutral"
            content = f"EMOTION: {tag}\nZH: {zh[:460]}\nJA: {ja[:460]}"
        else:
            content = zh[:920]
        append(role, content)

    # Recalled text is untrusted data. Keep it out of the system role and omit
    # source IDs, raw conversation excerpts and unrelated database fields.
    current = {"参考记录": _references(memories), "来电者本轮发言": text}
    append("user", json.dumps(current, ensure_ascii=False))
    if camera is not None:
        # Only the final user turn becomes multimodal. No media in history,
        # proactive openings, system instructions or the reflection queue.
        messages[-1]["content"] = [
            {"type": "text", "text": messages[-1]["content"]},
            {"type": "image_url", "image_url": {"url": camera}},
        ]
    return messages


def _json(data):
    try:
        return json.loads(data)
    except (ValueError, RecursionError):
        raise BrainError("模型接口返回的数据无法解析，请检查 API 基址和接口协议。") from None


def _chunk(data):
    """Handle both a choices[].delta and a non-streaming choices[].message."""
    obj = _json(data)
    if not isinstance(obj, dict) or obj.get("error"):
        raise BrainError("模型服务返回了错误，请检查配置、额度和服务状态。")
    if obj.get("choices") == []:  # Optional usage event
        return "", False
    try:
        choice = obj["choices"][0]
        reason = choice.get("finish_reason")
        message = choice.get("delta") or choice.get("message") or {}
        content = message.get("content") or ""
        if isinstance(content, list):
            content = "".join(part["text"] for part in content if part.get("type") == "text")
        if not isinstance(content, str):
            raise TypeError
    except (KeyError, TypeError, AttributeError, IndexError):
        raise BrainError("接口没有返回 Chat Completions 格式的消息。") from None
    if reason == "length":
        raise BrainError("模型输出被截断，请缩短问题或调整模型的输出上限。")
    if reason == "content_filter" or message.get("refusal"):
        raise BrainError("模型未能回答这条消息，请换一种问法。")
    return content, bool(reason)


async def _tokens(client, endpoint, payload):
    """Retry without streaming only after an explicit stream-parameter rejection."""
    for stream in ((True, False) if payload.get("stream", True) else (False,)):
        async with client.stream("POST", endpoint, json={**payload, "stream": stream}) as response:
            code = response.status_code
            if not response.is_success:
                if stream and code in {400, 422}:
                    detail = (await response.aread())[:8192]
                    if re.search(rb"\bstream(?:ing)?\b", detail, re.I):
                        continue
                if code in {400, 413, 415, 422} and isinstance(payload["messages"][-1]["content"], list):
                    raise VisionError(f"模型未接受带图请求（HTTP {code}）。请选用支持图片输入的对话模型，或关闭摄像头后重试。")
                raise _provider_error(code)

            # Some providers silently ignore stream=true. Detect the body shape
            # even if the server omitted Content-Type.
            body = []
            sse = False
            async for line in response.aiter_lines():
                line = line.strip().lstrip("\ufeff")
                if not line or line.startswith((":", "event:", "id:", "retry:")):
                    continue
                if line.startswith("data:"):
                    sse = True
                    data = line[5:].strip()
                    if data == "[DONE]":
                        return
                    if data:
                        token, stop = _chunk(data)
                        if token:
                            yield token
                        if stop:
                            return
                elif not sse:
                    body.append(line)
            if not sse:
                token, _ = _chunk("\n".join(body))
                yield token
            else:
                raise BrainError("对话流提前中断，未收到完整回复。")
            return


_THINK = re.compile(r"<think\b[^>]*>.*?(?:</think\s*>|\Z)|<[^>]*\Z", re.I | re.S)
_FIELD_NAME = r"[A-Za-z_][A-Za-z_0-9-]*"
_LABEL = re.compile(rf"^({_FIELD_NAME})\s*[:：]\s*(.*)$")


def _join_text(previous, value):
    if previous and value and previous[-1] not in "。！？!?" and not previous[-1].isspace():
        return previous + " " + value
    return previous + value


def _segments(clean, final):
    """A newline can wrap a field. A label or fence closes it for playback."""
    key, value = None, ""
    for line in clean.splitlines(keepends=True):
        part = line.strip()
        if not part:
            continue
        match = _LABEL.match(part)
        if match or part.startswith("```") or part.lower().startswith("</think"):
            if key:
                yield key, value, True
            key, value = (match[1].lower(), match[2].strip()) if match else (None, "")
            if key not in ("emotion", "zh", "ja"):
                key = None
        elif key in ("zh", "ja"):
            # A streamed "J" may still turn into "JA:", not a continuation.
            if not final and not line.endswith(("\r", "\n")) and (
                    part in ("`", "``") or re.fullmatch(_FIELD_NAME, part)):
                continue
            value = _join_text(value, part)
    if key:
        yield key, value, False


def _snapshot(raw: str, final=False, *, with_pairs=False):
    """Keep partial subtitles visible without changing already queued speech."""
    clean = _THINK.sub("", raw).lstrip()
    if clean.startswith("```"):
        clean = re.sub(r"^```\w*\s*|```\s*$", "", clean)
    fields = {"zh": "", "ja": "", "emotion": "neutral"}
    pairs, complete = [], 0

    def direction(value):
        tag, _, face = value.lower().replace("｜", "|").partition("|")
        tag, face = tag.strip(), face.strip()
        if tag not in _EMOTIONS:
            return "neutral", ""
        return tag, face if face in FACES else ""

    def add_pair(zh, ja, face):
        line = fields["emotion"], zh, ja
        pairs.append((*line, face) if face else line)

    if clean.startswith("{"):
        if not final:
            return None
        record = _json(clean)
        if isinstance(record, dict):
            for key in fields:
                if isinstance(record.get(key), str):
                    fields[key] = _THINK.sub("", record[key]).strip()
        fields["emotion"], face = direction(fields["emotion"])
        add_pair(fields["zh"], fields["ja"], face)
    else:
        subtitle = face = ""
        for key, value, closed in _segments(clean, final):
            if key == "emotion":
                fields[key], face = direction(value)
                continue
            fields[key] = _join_text(fields[key], value)
            if key == "zh":
                subtitle = _join_text(subtitle, value)
            elif value and with_pairs:
                add_pair(subtitle, value, face)
                # A one-shot accent never leaks to an unlabelled continuation.
                subtitle = face = ""
                if closed:
                    complete = len(pairs)
    if final and not (fields["zh"] and fields["ja"]):
        raise BrainError(_BAD_REPLY)
    if with_pairs:
        fields.update(pairs=pairs, complete=complete)
    return fields if fields["zh"] else None


async def _completion(messages, *, streaming):
    """Shared transport for the live character and the background reviewer."""
    endpoint, model, key = _config()
    payload = {"model": model, "messages": messages, "stream": streaming}
    deadline = asyncio.get_running_loop().time() + _DEADLINE
    size = 0
    async with _model_client(endpoint, key) as client:
        async with aclosing(_tokens(client, endpoint, payload)) as tokens:
            while True:
                # Do not keep a timeout context open while yielding to the
                # WebSocket consumer. Its own work must not be cancelled.
                async with asyncio.timeout_at(deadline):
                    token = await anext(tokens, None)
                if token is None:
                    break
                size += len(token)
                if size > 24000:
                    raise BrainError("本次回复过长，请缩短问题后重试。")
                yield token


async def complete(messages: list[dict]) -> str:
    """One non-streamed completion, without the live persona or bilingual parser."""
    raw = "".join([s async for s in _completion(messages, streaming=False)])
    return _THINK.sub("", raw).strip()


async def reply(text: str, history: list[dict], memories: list[dict], affect: dict,
                *, proactive: bool = False, with_pairs: bool = False, lab=None, camera=None):
    """Yield cumulative subtitles and speech. Cancellation closes the HTTP stream."""
    prompts = _messages(text, history, memories, affect, proactive, lab=lab, camera=camera)
    raw, prior = "", None
    async with aclosing(_completion(prompts, streaming=True)) as tokens:
        async for token in tokens:
            raw += token
            snapshot = _snapshot(raw, with_pairs=with_pairs)
            if snapshot and snapshot != prior:
                prior = snapshot
                yield snapshot
    final = _snapshot(raw, final=True, with_pairs=with_pairs)
    if final != prior:
        yield final
