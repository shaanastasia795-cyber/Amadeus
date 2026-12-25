"""Offline Qwen3-Embedding-0.6B via the pinned llama.cpp b13683 CPU C ABI."""

from __future__ import annotations

import atexit
import ctypes as ct
import hashlib
import os
from pathlib import Path
import threading


HOME = Path(__file__).resolve().parents[1] / "models" / "embedding"
MODEL = "Qwen3-Embedding-0.6B-Q8_0"
WEIGHTS = MODEL + ".gguf"
SHA256 = "06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439"
DLL_DIGEST = "d107ac349205474ea00409d4af3cffe395370a59c04675ae4804c33f6dad6ec2"
DIM = 1024
MAX_TOKENS = 512
MAX_SEQUENCES = 16
INSTRUCTION = "Given a conversation, retrieve relevant personal memories, preferences, events and plans."
_lock = threading.Lock()
_engine = None
_error = None


def status() -> dict:
    """Cheap status even when called while the first inference is loading."""
    try:
        available = (os.name == "nt" and ct.sizeof(ct.c_void_p) == 8 and _error is None
                     and (HOME / WEIGHTS).stat().st_size == 639150592
                     and all((HOME / name).is_file() for name in
                             ("llama.dll", "ggml.dll", "ggml-base.dll", "libomp.dll", "ggml-cpu-x64.dll")))
    except OSError:
        available = False
    return dict(available=available, model=MODEL, dimensions=DIM, loaded=_engine is not None,
                backend="llama.cpp b13683 CPU", error=_error)


def verify(directory: Path) -> None:
    """The by-value ctypes structures below are tied to this exact DLL build."""
    digest = hashlib.sha256()
    for dll in sorted(directory.glob("*.dll"), key=lambda p: p.name):
        with dll.open("rb") as src:
            digest.update(dll.name.encode() + hashlib.file_digest(src, "sha256").digest())
    if digest.hexdigest() != DLL_DIGEST:
        raise RuntimeError("向量运行库版本或文件校验失败，请重新安装。")
    with (directory / WEIGHTS).open("rb") as src:
        if hashlib.file_digest(src, "sha256").hexdigest() != SHA256:
            raise RuntimeError("向量模型校验失败，请重新安装。")


P, I, F, B = ct.c_void_p, ct.c_int32, ct.c_float, ct.c_bool
IP = ct.POINTER(I)


def _fields(t, names):
    return [(name, t) for name in names.split()]


# https://github.com/ggml-org/llama.cpp/blob/b13683/include/llama.h
class _ModelParams(ct.Structure):
    _fields_ = (
        _fields(P, "devices tensor_buft_overrides") +
        _fields(I, "n_gpu_layers split_mode load_mode lazy_mode main_gpu") +
        _fields(P, "tensor_split progress_callback progress_callback_user_data kv_overrides") +
        _fields(B, "vocab_only check_tensors use_extra_bufts no_host no_alloc load_mtp")
    )


class _ContextParams(ct.Structure):
    _fields_ = (
        _fields(ct.c_uint32, "n_ctx n_batch n_ubatch n_seq_max n_rs_seq n_outputs_max n_outputs_max_per_seq") +
        _fields(I, "n_threads n_threads_batch ctx_type rope_scaling_type pooling_type attention_type flash_attn_type") +
        _fields(F, "rope_freq_base rope_freq_scale yarn_ext_factor yarn_attn_factor yarn_beta_fast yarn_beta_slow") +
        [("yarn_orig_ctx", ct.c_uint32)] + _fields(P, "cb_eval cb_eval_user_data") +
        _fields(I, "type_k type_v") + [("moe_cache_size", ct.c_size_t), ("moe_cache_cpu_share", F)] +
        _fields(P, "kv_offload_dir abort_callback abort_callback_data") +
        _fields(B, "embeddings offload_kqv no_perf op_offload swa_full kv_unified") +
        [("samplers", P), ("n_samplers", ct.c_size_t), ("ctx_other", P)]
    )


class _Batch(ct.Structure):
    _fields_ = [("n_tokens", I), ("token", IP), ("embd", ct.POINTER(F)), ("pos", IP),
                ("n_seq_id", IP), ("seq_id", ct.POINTER(IP)), ("logits", ct.POINTER(ct.c_int8))]


def _bind(lib, name, result, *args):
    function = getattr(lib, name)
    function.argtypes = args
    function.restype = result
    return function


class _Encoder:
    def __init__(self):
        if tuple(map(ct.sizeof, (_ModelParams, _ContextParams, _Batch))) != (80, 184, 56):
            raise RuntimeError("llama.cpp 需要 64 位 Windows 运行时。")
        verify(HOME)
        with os.add_dll_directory(str(HOME)):
            self.ggml = ct.CDLL(str(HOME / "ggml.dll"))
            api = self.api = ct.CDLL(str(HOME / "llama.dll"))
            _bind(self.ggml, "ggml_backend_load_all_from_path", None, ct.c_char_p)(str(HOME).encode())
        _bind(api, "llama_backend_init", None)
        _bind(api, "llama_backend_free", None)
        _bind(api, "llama_model_default_params", _ModelParams)
        _bind(api, "llama_context_default_params", _ContextParams)
        _bind(api, "llama_model_load_from_file", P, ct.c_char_p, _ModelParams)
        _bind(api, "llama_model_free", None, P)
        _bind(api, "llama_model_n_embd_out", I, P)
        _bind(api, "llama_model_get_vocab", P, P)
        _bind(api, "llama_init_from_model", P, P, _ContextParams)
        _bind(api, "llama_free", None, P)
        _bind(api, "llama_get_memory", P, P)
        _bind(api, "llama_memory_clear", None, P, B)
        _bind(api, "llama_tokenize", I, P, ct.c_char_p, I, IP, I, B, B)
        _bind(api, "llama_vocab_eos", I, P)
        _bind(api, "llama_batch_init", _Batch, I, I, I)
        _bind(api, "llama_batch_free", None, _Batch)
        _bind(api, "llama_decode", I, P, _Batch)
        _bind(api, "llama_get_embeddings_seq", ct.POINTER(F), P, I)
        _bind(api, "llama_log_set", None, P, P)
        self._quiet = ct.CFUNCTYPE(None, I, ct.c_char_p, P)(lambda *_: None)
        api.llama_log_set(self._quiet, None)
        api.llama_backend_init()
        self.model = self.ctx = None
        try:
            params = api.llama_model_default_params()
            params.n_gpu_layers = 0
            self.model = api.llama_model_load_from_file(str(HOME / WEIGHTS).encode(), params)
            if not self.model or api.llama_model_n_embd_out(self.model) != DIM:
                raise RuntimeError("无法载入 1024 维 Qwen 向量模型。")
            self.vocab = api.llama_model_get_vocab(self.model)
            self.eos = api.llama_vocab_eos(self.vocab)
            config = api.llama_context_default_params()
            config.embeddings = config.kv_unified = True
            config.pooling_type = 3  # LLAMA_POOLING_TYPE_LAST, at the final EOS token
            config.n_ctx = config.n_batch = config.n_ubatch = MAX_TOKENS
            config.n_seq_max = MAX_SEQUENCES
            config.n_threads = config.n_threads_batch = min(6, max(1, (os.cpu_count() or 2) // 2))
            self.ctx = api.llama_init_from_model(self.model, config)
            if not self.ctx:
                raise RuntimeError("无法初始化向量推理上下文。")
            self.memory = api.llama_get_memory(self.ctx)
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.ctx:
            self.api.llama_free(self.ctx)
        if self.model:
            self.api.llama_model_free(self.model)
        self.api.llama_backend_free()
        self.api.llama_log_set(None, None)

    def tokenize(self, text):
        raw = text[:8192].encode()
        ids = (I * (len(raw) + 8))()
        count = self.api.llama_tokenize(self.vocab, raw, len(raw), ids, len(ids), False, False)
        if count < 0:
            raise RuntimeError("无法为记忆文本分词。")
        return ids[:min(count, MAX_TOKENS - 1)] + [self.eos]

    def batch(self, sequences, output):
        import numpy as np

        # Never share attention between documents or leave data across requests.
        api = self.api
        batch = api.llama_batch_init(sum(map(len, sequences)), 0, 1)
        try:
            i = 0
            for seq, tokens in enumerate(sequences):
                for pos, token in enumerate(tokens):
                    batch.token[i] = token
                    batch.pos[i] = pos
                    batch.n_seq_id[i] = 1
                    batch.seq_id[i][0] = seq
                    batch.logits[i] = 1
                    i += 1
            batch.n_tokens = i
            if api.llama_decode(self.ctx, batch) != 0:
                raise RuntimeError("本地向量推理失败。")
            for seq in range(len(sequences)):
                row = api.llama_get_embeddings_seq(self.ctx, seq)
                if not row:
                    raise RuntimeError("向量模型未返回结果。")
                output[seq] = np.ctypeslib.as_array(row, shape=(DIM,))
        finally:
            api.llama_batch_free(batch)
            if self.memory:
                api.llama_memory_clear(self.memory, True)


def encode(texts: list[str], *, query=False):
    """Return L2-normalized float32 vectors. Only queries receive the task instruction."""
    global _engine, _error
    import numpy as np

    if not isinstance(texts, list) or not all(isinstance(s, str) for s in texts):
        raise TypeError("texts 应为字符串列表")
    result = np.empty((len(texts), DIM), dtype=np.float32)
    if not texts:
        return result
    with _lock:
        if _engine is None:
            if not status()["available"]:
                raise RuntimeError(_error or "找不到本地向量模型或 CPU 运行库。")
            try:
                _engine = _Encoder()
                atexit.register(_engine.close)
            except Exception as exc:
                _error = "向量引擎加载失败，请检查本地模型和运行库。"
                raise RuntimeError(_error) from exc
        prefix = f"Instruct: {INSTRUCTION}\nQuery: " if query else ""
        batch, total = [], 0
        for i, text in enumerate(texts):
            tokens = _engine.tokenize(prefix + text.strip())
            if total + len(tokens) > MAX_TOKENS or len(batch) == MAX_SEQUENCES:
                _engine.batch(batch, result[i-len(batch):i])
                batch, total = [], 0
            batch.append(tokens)
            total += len(tokens)
        _engine.batch(batch, result[-len(batch):])
    lengths = np.linalg.norm(result, axis=1, keepdims=True)
    if not np.isfinite(lengths).all() or np.any(lengths < 1e-10):
        raise RuntimeError("模型返回了无效向量。")
    result /= lengths
    return result
