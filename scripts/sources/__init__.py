"""Shared types and helpers for chat-to-md source adapters."""

from __future__ import annotations

import mimetypes
import re
from dataclasses import dataclass, field
from typing import Any

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg"}
DOC_EXTS = {".pdf", ".html", ".htm", ".csv", ".txt"}


@dataclass
class RawAttachment:
    """Source-agnostic attachment reference or inline payload."""

    name: str
    mime: str = ""
    source: str = "file"
    source_path: str | None = None
    data: bytes | None = None
    missing_reason: str | None = None


@dataclass
class RawTurn:
    """Normalized user/assistant turn prior to exclusion filtering."""

    raw_turn: int
    user_time: str
    user_text: str
    attachments: list[RawAttachment] = field(default_factory=list)
    assistant: list[dict[str, Any]] = field(default_factory=list)
    raw_user_text: str = ""


@dataclass
class ExtractedConversation:
    """Result returned by a source adapter."""

    source: str
    conv_id: str
    metadata: dict[str, Any]
    raw_turns: list[RawTurn]
    suggested_name: str = ""


def sanitize_filename(name: str, max_len: int = 80) -> str:
    """Sanitize a string into a safe single filename component."""
    cleaned = re.sub(r'[/\\:*?"<>|\x00-\x1f\x7f\r\n\t]+', "_", name or "")
    cleaned = re.sub(r"\s+", "_", cleaned)
    cleaned = re.sub(r"_+", "_", cleaned)
    cleaned = cleaned.strip(" ._")
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip(" ._")
    return cleaned


def guess_ext(mime: str, fallback: str = ".bin") -> str:
    """Guess a file extension from a MIME type."""
    if mime:
        ext = mimetypes.guess_extension(mime.split(";")[0].strip())
        if ext:
            return ".jpg" if ext == ".jpe" else ext
    return fallback
