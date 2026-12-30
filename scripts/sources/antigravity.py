"""Antigravity JSONL transcript source adapter."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from urllib.request import url2pathname

from sources import DOC_EXTS, IMAGE_EXTS, ExtractedConversation, RawAttachment, RawTurn

try:
    from datetime import UTC
except ImportError:  # Python < 3.11
    from datetime import timedelta, timezone

    UTC = timezone(timedelta(0))

USER_REQUEST_RE = re.compile(r"<USER_REQUEST>\s*\n?(.*?)\n?\s*</USER_REQUEST>", re.S)
LOCAL_TIME_RE = re.compile(r"The current local time is:\s*([0-9T:+\-\.Z]+)")
MENTION_RE = re.compile(r"@\[([^\]]+)\]")


def default_brain_dir() -> Path:
    return Path.home() / ".gemini" / "antigravity" / "brain"


def normalize_media_path(raw: str) -> str:
    """Normalize a local file path or file:// URI to a filesystem path."""
    s = raw.strip()
    if s.lower().startswith("file://"):
        return url2pathname(urlparse(s).path)
    return s


def parse_user_input(raw_content: str, created_at: str) -> tuple[str, str, list[str]]:
    """Extract (user_text, timestamp, referenced_paths) from USER_INPUT content."""
    m = USER_REQUEST_RE.search(raw_content)
    user_text = m.group(1).strip() if m else raw_content.strip()

    ts_m = LOCAL_TIME_RE.search(raw_content)
    timestamp = ts_m.group(1).rstrip(".") if ts_m else created_at

    ref_paths: list[str] = []
    for pm in MENTION_RE.finditer(user_text):
        candidate = pm.group(1).strip()
        if not (os.path.isabs(candidate) and Path(candidate).is_file()):
            continue
        ext = Path(candidate).suffix.lower()
        if (ext in IMAGE_EXTS or ext in DOC_EXTS) and candidate not in ref_paths:
            ref_paths.append(candidate)

    return user_text, timestamp, ref_paths


def restore_truncated_content(obj: dict[str, Any], full_lines: list[str], idx: int) -> None:
    if idx >= len(full_lines):
        return
    try:
        full_obj = json.loads(full_lines[idx])
    except json.JSONDecodeError:
        return
    if "content" in full_obj:
        obj["content"] = full_obj["content"]


def load_jsonl_with_full(transcript_path: Path) -> list[dict[str, Any]]:
    """Load transcript.jsonl, consulting transcript_full.jsonl only for truncated lines."""
    full_path = transcript_path.parent / "transcript_full.jsonl"
    full_lines: list[str] | None = None

    entries: list[dict[str, Any]] = []
    with transcript_path.open("r", encoding="utf-8") as f:
        for idx, raw_line in enumerate(f):
            line = raw_line.strip()
            if not line:
                continue
            obj = json.loads(line)
            tf = obj.get("truncated_fields") or []
            if "content" in tf and full_path.is_file():
                if full_lines is None:
                    full_lines = full_path.read_text(encoding="utf-8").splitlines()
                restore_truncated_content(obj, full_lines, idx)
            entries.append(obj)
    return entries


def collect_structured_media(entry: dict[str, Any], refs: list[str]) -> None:
    for field in ("media", "images", "attachments"):
        val = entry.get(field)
        if not isinstance(val, list):
            continue
        for item in val:
            raw_p = (
                (item.get("path") or item.get("uri") or item.get("file_path"))
                if isinstance(item, dict)
                else item
            )
            if not isinstance(raw_p, str):
                continue
            p = normalize_media_path(raw_p)
            if p and p not in refs:
                refs.append(p)


def group_raw_turns(
    entries: list[dict[str, Any]],
    include_commentary: bool = False,
) -> list[RawTurn]:
    raw_turns: list[RawTurn] = []
    cur: RawTurn | None = None
    for entry in entries:
        etype = entry.get("type")
        if etype == "USER_INPUT":
            if cur is not None:
                raw_turns.append(cur)
            utext, uts, refs = parse_user_input(
                entry.get("content") or "", entry.get("created_at") or ""
            )
            collect_structured_media(entry, refs)
            attachments = [
                RawAttachment(name=Path(p).name, source="file", source_path=p) for p in refs
            ]
            cur = RawTurn(
                raw_turn=len(raw_turns) + 1,
                user_time=uts,
                user_text=utext,
                attachments=attachments,
            )
        elif etype == "PLANNER_RESPONSE" and cur is not None:
            has_tool_calls = bool(entry.get("tool_calls"))
            if not include_commentary and has_tool_calls:
                continue
            txt = (entry.get("content") or "").strip()
            if txt:
                cur.assistant.append(
                    {
                        "time": entry.get("created_at") or "",
                        "model": entry.get("model") or "",
                        "phase": "commentary" if has_tool_calls else "final_answer",
                        "text": txt,
                    }
                )
    if cur is not None:
        raw_turns.append(cur)
    return raw_turns


def summarize_transcript_file(conv_id: str, tpath: Path) -> dict[str, Any] | None:
    first_prompt = ""
    user_turns = 0
    try:
        with tpath.open("r", encoding="utf-8") as f:
            for line in f:
                obj = json.loads(line)
                if obj.get("type") != "USER_INPUT":
                    continue
                user_turns += 1
                if not first_prompt:
                    ut, _, _ = parse_user_input(obj.get("content", ""), "")
                    first_prompt = ut.replace("\n", " ")[:100]
    except Exception:
        return None
    mtime = datetime.fromtimestamp(tpath.stat().st_mtime, tz=UTC).isoformat()
    return {
        "id": conv_id,
        "updated": mtime,
        "raw_turns": user_turns,
        "first_prompt": first_prompt,
        "transcript_path": str(tpath),
    }


def list_conversations(brain_dir: Path) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    if not brain_dir.is_dir():
        return results
    for conv_dir in sorted(brain_dir.iterdir()):
        tpath = conv_dir / ".system_generated" / "logs" / "transcript.jsonl"
        if not tpath.is_file():
            continue
        summary = summarize_transcript_file(conv_dir.name, tpath)
        if summary is not None:
            results.append(summary)
    results.sort(key=lambda x: x["updated"], reverse=True)
    return results


def resolve_transcript(
    conv_id: str | None,
    transcript: Path | None,
    brain_dir: Path,
) -> tuple[str, Path]:
    if transcript is not None:
        tpath = transcript.expanduser().resolve()
        cid = conv_id or tpath.parents[2].name
        return cid, tpath
    if conv_id:
        cid = conv_id.strip()
        tpath = brain_dir / cid / ".system_generated" / "logs" / "transcript.jsonl"
        return cid, tpath
    raise ValueError("Specify --list, --conversation <id>, or --transcript <path>.")


def extract_conversation(
    conv_id: str | None,
    transcript: Path | None,
    brain_dir: Path,
    include_commentary: bool = False,
) -> ExtractedConversation:
    cid, tpath = resolve_transcript(conv_id, transcript, brain_dir)
    if not tpath.is_file():
        raise FileNotFoundError(f"transcript not found: {tpath}")

    raw_turns = group_raw_turns(
        load_jsonl_with_full(tpath),
        include_commentary=include_commentary,
    )
    return ExtractedConversation(
        source="antigravity",
        conv_id=cid,
        metadata={
            "id": cid,
            "transcript_path": str(tpath),
            "created": raw_turns[0].user_time if raw_turns else "",
            "updated": raw_turns[-1].user_time if raw_turns else "",
        },
        raw_turns=raw_turns,
    )
