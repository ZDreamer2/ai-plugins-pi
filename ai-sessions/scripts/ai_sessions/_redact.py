"""Lightweight regex redaction for secrets and tokens before SQLite/FTS writes."""

from __future__ import annotations

import re

REDACTED = "[REDACTED]"

_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Private key blocks
    (
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"
        ),
        REDACTED,
    ),
    # Authorization / CSRF / API-key HTTP headers
    (
        re.compile(
            r"(?i)(\b(?:authorization|x-api-key|x-antigravity-csrf-token|private-token)\s*[:=]\s*(?:bearer\s+|basic\s+)?)([^\s'\"`]+)"
        ),
        rf"\1{REDACTED}",
    ),
    # Well-known API key prefixes
    (
        re.compile(
            r"\b(?:sk-(?:ant-|proj-|or-v1-)?[A-Za-z0-9_\-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|glpat-[A-Za-z0-9_\-]{16,}|AIza[0-9A-Za-z_\-]{28,}|AKIA[0-9A-Z]{16})\b"
        ),
        REDACTED,
    ),
    # Embedded credentials in URLs: scheme://user:pass@host
    (
        re.compile(r"([a-zA-Z][a-zA-Z0-9+.\-]*://[^/\s:@]+:)([^/\s@]+)(@)"),
        rf"\1{REDACTED}\3",
    ),
    # Env/config assignments like TOKEN=..., API_KEY=..., PASSWORD=...
    (
        re.compile(
            r"(?i)(\b[A-Z0-9_]*(?:TOKEN|SECRET|PASSWORD|PASSWD|API_KEY|APIKEY|ACCESS_KEY|CREDENTIAL)\s*=\s*['\"]?)([^\s'\"`,;]{6,})(['\"]?)"
        ),
        rf"\1{REDACTED}\3",
    ),
    # CLI flags like --token <val>, --password=<val>, --api-key <val>
    (
        re.compile(
            r"(?i)(--(?:token|api[-_]?key|password|secret|auth[-_]?token)(?:=|\s+)['\"]?)([^\s'\"`]{6,})(['\"]?)"
        ),
        rf"\1{REDACTED}\3",
    ),
)


def redact_text(text: str | None, *, max_chars: int | None = None) -> str | None:
    """Redact common credential patterns from text and optionally truncate."""
    if text is None:
        return None
    cleaned = text
    for pattern, repl in _PATTERNS:
        cleaned = pattern.sub(repl, cleaned)
    if max_chars is not None and len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars] + "..."
    return cleaned
