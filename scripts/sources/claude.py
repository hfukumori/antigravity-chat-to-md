"""Claude Code (Desktop App / VS Code Extension / CLI) JSONL source adapter."""

from __future__ import annotations

import base64
import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from sources import ExtractedConversation, RawAttachment, RawTurn, guess_ext, sanitize_filename

try:
    from datetime import UTC
except ImportError:  # Python < 3.11
    from datetime import timedelta, timezone

    UTC = timezone(timedelta(0))

CLAUDE_MARKER_TYPES = {
    "api-request-route",
    "queue-operation",
    "file-history-snapshot",
    "custom-title",
    "last-prompt",
    "api-request",
}
COMMAND_ONLY_RE = re.compile(
    r"^\s*(?:<(local-command-stdout|local-command-caveat|command-name|"
    r"command-message|command-args|system-reminder)\b[^>]*>.*?</\1>\s*)+$",
    re.S | re.I,
)


def default_claude_dir() -> Path:
    cfg = os.environ.get("CLAUDE_CONFIG_DIR")
    if cfg:
        return Path(cfg).expanduser()
    return Path.home() / ".claude"


def iter_session_files(claude_dir: Path) -> list[Path]:
    """Return top-level project session JSONL files (excluding subagent agent-*.jsonl)."""
    projects_dir = claude_dir / "projects"
    if not projects_dir.is_dir():
        return []
    files: list[Path] = []
    for proj in sorted(projects_dir.iterdir()):
        if not proj.is_dir():
            continue
        for p in proj.glob("*.jsonl"):
            if p.is_file() and not p.name.startswith("agent-"):
                files.append(p)
    return files


def find_session_by_id(claude_dir: Path, session_id: str) -> Path | None:
    target = session_id.strip().lower()
    if not target:
        return None
    for path in iter_session_files(claude_dir):
        if path.stem.lower() == target:
            return path
    return None


def is_claude_transcript(path: Path) -> bool:
    """Return True if the JSONL file looks like a Claude Code session transcript."""
    try:
        with path.open("r", encoding="utf-8") as f:
            for _ in range(10):
                line = f.readline()
                if not line:
                    break
                line = line.strip()
                if not line:
                    continue
                obj = json.loads(line)
                return (
                    "sessionId" in obj
                    or obj.get("type") in CLAUDE_MARKER_TYPES
                    or (
                        obj.get("type") in ("user", "assistant")
                        and isinstance(obj.get("message"), dict)
                    )
                )
    except (OSError, ValueError):
        return False
    return False


def read_sidecar_title(session_path: Path) -> str:
    """Read customTitle from <session-uuid>/custom-title.json if present."""
    title_file = session_path.with_suffix("") / "custom-title.json"
    if not title_file.is_file():
        return ""
    try:
        obj = json.loads(title_file.read_text(encoding="utf-8"))
        return str(obj.get("customTitle") or "").strip()
    except (OSError, ValueError):
        return ""


def decode_claude_image(item: dict[str, Any], seq: int) -> RawAttachment:
    """Convert an Anthropic Messages API image block into a RawAttachment."""
    src = item.get("source")
    if not isinstance(src, dict):
        return RawAttachment(
            name=f"image_{seq:02d}.png",
            source="inline",
            missing_reason="missing image source",
        )
    stype = src.get("type")
    mime = str(src.get("media_type") or "image/png").strip()
    name = f"image_{seq:02d}{guess_ext(mime, fallback='.png')}"
    if stype == "base64" and isinstance(src.get("data"), str):
        try:
            blob = base64.b64decode(src["data"])
        except Exception as exc:
            return RawAttachment(
                name=name,
                mime=mime,
                source="inline",
                missing_reason=f"base64 decode failed: {exc}",
            )
        return RawAttachment(name=name, mime=mime, source="inline", data=blob)
    return RawAttachment(
        name=name,
        mime=mime,
        source="inline",
        missing_reason=f"unsupported image source type: {stype}",
    )


def _collect_user_blocks(content: list[Any]) -> tuple[list[str], list[RawAttachment]]:
    text_parts: list[str] = []
    attachments: list[RawAttachment] = []
    for item in content:
        if not isinstance(item, dict):
            continue
        itype = item.get("type")
        if itype == "text":
            txt = (item.get("text") or "").strip()
            if txt:
                text_parts.append(txt)
        elif itype == "image":
            attachments.append(decode_claude_image(item, len(attachments) + 1))
    return text_parts, attachments


def parse_user_content(content: Any) -> tuple[str, str, list[RawAttachment]] | None:
    """Parse Claude Code user message content. Returns (user_text, raw_text, attachments) or None."""
    if isinstance(content, str):
        cleaned = content.strip()
        if not cleaned or COMMAND_ONLY_RE.match(cleaned):
            return None
        return cleaned, content, []

    if not isinstance(content, list):
        return None

    text_parts, attachments = _collect_user_blocks(content)
    raw_text = "\n\n".join(text_parts).strip()
    if not raw_text and not attachments:
        return None
    if not attachments and COMMAND_ONLY_RE.match(raw_text):
        return None
    return raw_text, raw_text, attachments


def extract_assistant_blocks(content: Any) -> tuple[str, bool]:
    """Return (joined_text, has_tool_use) for a Claude Code assistant message."""
    if isinstance(content, str):
        return content.strip(), False
    if not isinstance(content, list):
        return "", False

    texts: list[str] = []
    has_tool_use = False
    for item in content:
        if not isinstance(item, dict):
            continue
        itype = item.get("type")
        if itype == "tool_use":
            has_tool_use = True
        elif itype == "text":
            txt = (item.get("text") or "").strip()
            if txt:
                texts.append(txt)
    return "\n\n".join(texts), has_tool_use


def load_entries(path: Path) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict):
                entries.append(obj)
    return entries


def collect_tool_request_ids(entries: list[dict[str, Any]]) -> set[str]:
    """Find assistant requestIds that triggered tool_use (intermediate commentary steps)."""
    tool_reqs: set[str] = set()
    for obj in entries:
        if obj.get("type") != "assistant" or obj.get("isSidechain"):
            continue
        req_id = obj.get("requestId")
        if not isinstance(req_id, str) or not req_id:
            continue
        msg = obj.get("message") or {}
        if msg.get("stop_reason") == "tool_use":
            tool_reqs.add(req_id)
            continue
        _, has_tool_use = extract_assistant_blocks(msg.get("content"))
        if has_tool_use:
            tool_reqs.add(req_id)
    return tool_reqs


def group_raw_turns(
    entries: list[dict[str, Any]],
    include_commentary: bool = False,
) -> tuple[dict[str, str], list[RawTurn]]:
    """Group Claude Code JSONL entries into (meta, raw_turns)."""
    tool_reqs = collect_tool_request_ids(entries)
    meta = {"id": "", "title": "", "cwd": "", "version": ""}
    raw_turns: list[RawTurn] = []
    cur: RawTurn | None = None

    for obj in entries:
        etype = obj.get("type")
        _update_meta_from_entry(obj, etype, meta)
        if obj.get("isSidechain"):
            continue
        if etype == "user" and not obj.get("isMeta"):
            msg = obj.get("message") or {}
            parsed = parse_user_content(msg.get("content"))
            if parsed is None:
                continue
            user_text, raw_text, attachments = parsed
            cur = RawTurn(
                raw_turn=len(raw_turns) + 1,
                user_time=str(obj.get("timestamp") or ""),
                user_text=user_text,
                attachments=attachments,
                raw_user_text=raw_text,
            )
            raw_turns.append(cur)
        elif etype == "assistant" and cur is not None:
            _append_assistant_entry(obj, cur, tool_reqs, include_commentary)

    return meta, raw_turns


def _update_meta_from_entry(obj: dict[str, Any], etype: Any, meta: dict[str, str]) -> None:
    if not meta["id"] and obj.get("sessionId"):
        meta["id"] = str(obj["sessionId"]).strip()
    if etype == "custom-title" and obj.get("customTitle"):
        meta["title"] = str(obj["customTitle"]).strip()
    if not meta["cwd"] and obj.get("cwd"):
        meta["cwd"] = str(obj["cwd"])
    if not meta["version"] and obj.get("version"):
        meta["version"] = str(obj["version"])


def _append_assistant_entry(
    obj: dict[str, Any],
    cur: RawTurn,
    tool_reqs: set[str],
    include_commentary: bool,
) -> None:
    msg = obj.get("message") or {}
    txt, has_tool_use = extract_assistant_blocks(msg.get("content"))
    if not txt:
        return
    req_id = str(obj.get("requestId") or "")
    is_commentary = (
        msg.get("stop_reason") == "tool_use"
        or has_tool_use
        or (bool(req_id) and req_id in tool_reqs)
    )
    if not include_commentary and is_commentary:
        return
    cur.assistant.append(
        {
            "time": str(obj.get("timestamp") or ""),
            "model": str(msg.get("model") or ""),
            "phase": "commentary" if is_commentary else "final_answer",
            "text": txt,
        }
    )


def summarize_session_file(path: Path) -> dict[str, Any] | None:
    sid = path.stem
    title = read_sidecar_title(path)
    cwd = ""
    first_prompt = ""
    user_turns = 0

    try:
        with path.open("r", encoding="utf-8") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line:
                    continue
                obj = json.loads(line)
                etype = obj.get("type")
                if etype == "custom-title" and obj.get("customTitle"):
                    title = str(obj["customTitle"]).strip()
                elif not cwd and obj.get("cwd"):
                    cwd = str(obj["cwd"])
                if etype == "user" and not obj.get("isSidechain") and not obj.get("isMeta"):
                    parsed = parse_user_content((obj.get("message") or {}).get("content"))
                    if parsed is None:
                        continue
                    user_turns += 1
                    if not first_prompt:
                        first_prompt = parsed[0].replace("\n", " ")[:100]
    except Exception:
        return None

    mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC).isoformat()
    return {
        "id": sid,
        "title": title or first_prompt,
        "cwd": cwd,
        "updated": mtime,
        "raw_turns": user_turns,
        "first_prompt": first_prompt,
        "transcript_path": str(path),
    }


def list_conversations(claude_dir: Path, limit: int = 200) -> list[dict[str, Any]]:
    if not claude_dir.is_dir():
        return []
    results: list[dict[str, Any]] = []
    for path in iter_session_files(claude_dir):
        summary = summarize_session_file(path)
        if summary is not None:
            results.append(summary)
    results.sort(key=lambda x: x["updated"], reverse=True)
    return results[:limit]


def resolve_session(
    session_id: str | None,
    title: str | None,
    transcript: Path | None,
    claude_dir: Path,
) -> tuple[Path | None, list[dict[str, Any]] | None]:
    if transcript is not None:
        return transcript.expanduser().resolve(), None
    if session_id:
        found = find_session_by_id(claude_dir, session_id)
        if found is None:
            raise FileNotFoundError(f"Claude Code session not found: {session_id}")
        return found, None
    if title:
        query = title.strip().lower()
        matches = [
            c
            for c in list_conversations(claude_dir)
            if query in (c.get("title") or "").lower()
            or query in (c.get("first_prompt") or "").lower()
        ]
        if not matches:
            raise FileNotFoundError(f"no Claude Code session title matches: {title}")
        if len(matches) > 1:
            return None, matches
        return Path(matches[0]["transcript_path"]), None
    raise ValueError("Specify --list, --conversation <id>, --title <query>, or --transcript <path>.")


def extract_conversation(
    session_id: str | None,
    title: str | None,
    transcript: Path | None,
    claude_dir: Path,
    include_commentary: bool = False,
) -> tuple[ExtractedConversation | None, list[dict[str, Any]] | None]:
    """Extract a Claude Code session. Returns (conversation, None) or (None, candidates)."""
    tpath, candidates = resolve_session(session_id, title, transcript, claude_dir)
    if candidates is not None:
        return None, candidates
    assert tpath is not None
    if not tpath.is_file():
        raise FileNotFoundError(f"Claude Code transcript not found: {tpath}")

    meta, raw_turns = group_raw_turns(
        load_entries(tpath),
        include_commentary=include_commentary,
    )
    cid = meta["id"] or (session_id or "").strip() or tpath.stem
    title_str = meta["title"] or read_sidecar_title(tpath)
    suggested = sanitize_filename(title_str) if title_str else ""

    conv_meta: dict[str, Any] = {
        "id": cid,
        "title": title_str,
        "cwd": meta["cwd"],
        "version": meta["version"],
        "transcript_path": str(tpath),
        "created": raw_turns[0].user_time if raw_turns else "",
        "updated": raw_turns[-1].user_time if raw_turns else "",
    }
    return (
        ExtractedConversation(
            source="claude",
            conv_id=cid,
            metadata=conv_meta,
            raw_turns=raw_turns,
            suggested_name=suggested,
        ),
        None,
    )
