"""Sanitising text that crosses the Brain boundary (AI output, context, URLs)."""

import re
import unicodedata

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")
_MAX_CONTEXT_LEN = 500  # short values such as window titles
CONVERSATION_PROMPT_LEN = 2000
DESKTOP_CONTEXT_LEN = 4000

# The tag that marks untrusted text, opening or closing, however it is written.
_UNTRUSTED_TAG_RE = re.compile(r"<\s*/?\s*untrusted_context\s*/?\s*>?", re.IGNORECASE)

# Patterns commonly used in prompt injection attacks.
_INJECTION_PATTERNS = re.compile(
    r"(ignore previous|ignore all previous|you are now|system:|"
    r"assistant:|IMPORTANT:|disregard.*instructions|new instructions|"
    r"override.*system|forget everything)",
    re.IGNORECASE,
)


def _require_http_url(url: str) -> None:
    """Reject non-HTTP(S) URLs; urllib would also open file:// and custom schemes."""
    if not url.startswith(("http://", "https://")):
        raise ValueError(f"refusing non-HTTP URL: {url!r}")


def _sanitize_output(text: str) -> str:
    """Strip ANSI escape sequences and null bytes from AI output."""
    text = _ANSI_RE.sub("", text)
    text = text.replace("\x00", "")
    return text


def strip_untrusted_tags(text: str) -> str:
    """Remove ``<untrusted_context>`` tags, so text can't close the block it sits in."""
    return _UNTRUSTED_TAG_RE.sub(" ", text)


def clean_untrusted(text: str) -> str:
    """Strip null bytes, untrusted-context tags and common injection phrases.

    Phrases are looked for in the NFKC form, which catches full-width and other
    compatibility letters. Text without a match keeps its original characters:
    normalizing would rewrite Thai and some other scripts.
    """
    text = text.replace("\x00", "")
    normalized = unicodedata.normalize("NFKC", text)
    if _INJECTION_PATTERNS.search(normalized) or _UNTRUSTED_TAG_RE.search(normalized):
        text = _INJECTION_PATTERNS.sub("", normalized)
    return strip_untrusted_tags(text)


def _sanitize_context(context: str, limit: int = _MAX_CONTEXT_LEN) -> str:
    """Clean *context*, cut it to *limit* characters and mark it as untrusted."""
    return f"<untrusted_context>{clean_untrusted(context)[:limit]}</untrusted_context>"
