"""Fit a chat history into a model's context window.

Keeps the system prompt and the newest turns, drops the oldest, and leaves a
short extractive note of what was dropped so the model keeps the thread.
"""

from __future__ import annotations

from typing import Any

DEFAULT_LOCAL_TOKENS = 8192
DEFAULT_CLOUD_TOKENS = 128_000
RESERVE_TOKENS = 1024  # room for the reply
_NOTE_CHARS = 160
_MAX_NOTE_ITEMS = 12

# Substring of the model name -> context window in tokens, first match wins.
# Ollama entries checked at ollama.com/library, 2027-01-01.
_KNOWN = (
    ("claude", 200_000),
    ("gemini", 1_000_000),
    ("gpt-4o", 128_000),
    ("gpt-4.1", 1_000_000),
    ("gpt-5", 400_000),
    ("llama3.1", 128_000),
    ("llama3.2", 128_000),
    ("llama3.3", 128_000),
    ("qwen2.5", 32_768),
    ("qwen4", 1_000_000),
    ("qwen3.5", 256_000),
    ("qwen3.8", 256_000),
    ("qwen3-coder", 256_000),
    ("qwen3", 40_960),
    ("gpt-oss", 128_000),
    ("ministral-3", 256_000),
    ("mistral", 32_768),
    ("phi3", 4096),
    ("gemma4", 128_000),
    ("gemma", 8192),
)


def estimate_tokens(text: str) -> int:
    """Rough token count: 4 ASCII characters per token, 1 for any other character.

    Thai, Chinese and similar scripts take about one token per character, so
    counting them like English would overfill the context window.
    """
    ascii_chars = len(text.encode("ascii", "ignore"))
    return ascii_chars // 4 + (len(text) - ascii_chars) + 1


def context_limit(model: str, cloud: bool = False) -> int:
    """Best-known context window for *model*."""
    name = (model or "").lower()
    for key, size in _KNOWN:
        if key in name:
            return size
    return DEFAULT_CLOUD_TOKENS if cloud else DEFAULT_LOCAL_TOKENS


def _positive_int(value: Any, default: int) -> int:
    try:
        return int(value) if int(value) > 0 else default
    except (TypeError, ValueError):
        return default


def local_num_ctx(model: str, config: dict[str, Any] | None = None) -> int:
    """Context window to request from Ollama (``num_ctx``) for *model*.

    Ollama uses its own, often smaller, default unless told, and silently cuts
    what doesn't fit. Every request for a model must use the same value: a
    different one makes Ollama reload the model. A larger window costs memory,
    so the default is modest; ``local_context_tokens`` in the config changes it.
    """
    cfg = config or {}
    wanted = _positive_int(cfg.get("local_context_tokens"), DEFAULT_LOCAL_TOKENS)
    cap = _positive_int(cfg.get("max_context_tokens"), wanted)
    return min(wanted, cap, context_limit(model))


def context_budget(model: str, cloud: bool, config: dict[str, Any] | None = None) -> int:
    """Tokens a conversation may use with *model*."""
    if not cloud:
        return local_num_ctx(model, config)
    cap = _positive_int((config or {}).get("max_context_tokens"), 32_768)
    return min(context_limit(model, cloud=True), cap)


def fit_messages(
    messages: list[dict[str, str]], budget: int, reserve: int = RESERVE_TOKENS
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Drop the oldest non-system turns until the history fits.

    The system message (if first) and the newest message are always kept.

    Returns:
        ``(kept, dropped)``; dropped is in original order.
    """
    if not messages:
        return [], []
    system = [messages[0]] if messages[0].get("role") == "system" else []
    turns = messages[len(system) :]
    room = budget - reserve - sum(estimate_tokens(m["content"]) for m in system)
    kept: list[dict[str, str]] = []
    used = 0
    for m in reversed(turns):
        cost = estimate_tokens(m["content"])
        if kept and used + cost > room:
            break
        kept.append(m)
        used += cost
    kept.reverse()
    dropped = turns[: len(turns) - len(kept)]
    # A history should not start with an assistant turn.
    while len(kept) > 1 and kept[0].get("role") == "assistant":
        dropped.append(kept.pop(0))
    return system + kept, dropped


def summarize_dropped(dropped: list[dict[str, str]]) -> str:
    """Short extractive note listing what the user asked earlier."""
    items = [m["content"] for m in dropped if m.get("role") == "user"][-_MAX_NOTE_ITEMS:]
    if not items:
        return ""
    lines = []
    for text in items:
        one = " ".join(text.split())
        if len(one) > _NOTE_CHARS:
            one = one[: _NOTE_CHARS - 1] + "…"
        lines.append(f"- {one}")
    return "Earlier in this conversation (older turns omitted), the user asked:\n" + "\n".join(
        lines
    )
