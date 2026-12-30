"""OpenAI Codex (Desktop App / VS Code Extension / CLI) JSONL source adapter."""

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

UUID_SUFFIX_RE = re.compile(
    r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$",
    re.I,
)
IMAGE_OPEN_TAG_RE = re.compile(r"^\s*<image\b[^>]*>\s*$", re.S)
IMAGE_PATH_ATTR_RE = re.compile(r'\bpath="([^"]+)"')
IMAGE_CLOSE_TAG_RE = re.compile(r"^\s*</image>\s*$")
INJECTED_TAG_RE = re.compile(
    r"^\s*<(environment_context|permissions instructions|skills_instructions|"
    r"app-context|collaboration_mode|user_instructions|turn_aborted)\b.*?</\1>\s*$",
    re.S | re.I,
)
MY_REQUEST_RE = re.compile(
    r"^\s*#\s*Files mentioned by the user:\s*\n.*?^##\s*My request:\s*\n?",
    re.S | re.M,
)
DATA_URL_RE = re.compile(r"^data:([^;,]+)?;base64,(.+)$", re.S)


def default_codex_dir() -> Path:
    codex_home = os.environ.get("CODEX_HOME")
    if codex_home:
        return Path(codex_home).expanduser()
    return Path.home() / ".codex"


def iter_rollout_files(codex_dir: Path) -> list[Path]:
    """Return all rollout JSONL files under sessions/ and archived_sessions/."""
    files: list[Path] = []
    for sub in ("sessions", "archived_sessions"):
        root = codex_dir / sub
        if root.is_dir():
            files.extend(p for p in root.rglob("*.jsonl") if p.is_file())
    return files


def extract_id_from_filename(path: Path) -> str:
    m = UUID_SUFFIX_RE.search(path.stem)
    return m.group(1).lower() if m else path.stem


def find_rollout_by_id(codex_dir: Path, session_id: str) -> Path | None:
    target = session_id.strip().lower()
    if not target:
        return None
    for path in iter_rollout_files(codex_dir):
        if extract_id_from_filename(path) == target:
            return path
    return None


def is_codex_transcript(path: Path) -> bool:
    """Return True if the JSONL file looks like a Codex rollout transcript."""
    try:
        with path.open("r", encoding="utf-8") as f:
            for _ in range(5):
                line = f.readline()
                if not line:
                    break
                line = line.strip()
                if not line:
                    continue
                obj = json.loads(line)
                return obj.get("type") in (
                    "session_meta",
                    "response_item",
                    "event_msg",
                    "turn_context",
                )
    except (OSError, ValueError):
        return False
    return False


def load_session_index(codex_dir: Path) -> dict[str, dict[str, Any]]:
    """Read ~/.codex/session_index.jsonl into a dict keyed by lowercase session ID."""
    idx_path = codex_dir / "session_index.jsonl"
    index: dict[str, dict[str, Any]] = {}
    if not idx_path.is_file():
        return index
    try:
        with idx_path.open("r", encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                sid = str(obj.get("id") or "").strip().lower()
                if sid:
                    index[sid] = obj
    except OSError:
        return index
    return index


def unwrap_user_request(text: str) -> str:
    """Strip Codex's '# Files mentioned by the user: ... ## My request:' wrapper."""
    m = MY_REQUEST_RE.match(text)
    return text[m.end() :].strip() if m else text.strip()


def decode_input_image(
    image_url: str,
    pending_path: str | None,
    seq: int,
) -> RawAttachment:
    """Convert a Codex input_image item into a RawAttachment."""
    fallback_name = Path(pending_path).name if pending_path else ""
    m = DATA_URL_RE.match(image_url)
    if m:
        mime = (m.group(1) or "image/png").strip()
        name = fallback_name or f"image_{seq:02d}{guess_ext(mime, fallback='.png')}"
        try:
            data = base64.b64decode(m.group(2))
        except Exception as exc:
            return RawAttachment(
                name=name,
                mime=mime,
                source="inline",
                source_path=pending_path,
                missing_reason=f"base64 decode failed: {exc}",
            )
        return RawAttachment(
            name=name,
            mime=mime,
            source="inline",
            source_path=pending_path,
            data=data,
        )

    if image_url and not image_url.startswith(("http://", "https://")):
        name = fallback_name or Path(image_url).name or f"image_{seq:02d}.png"
        return RawAttachment(name=name, source="file", source_path=image_url)

    return RawAttachment(
        name=fallback_name or f"image_{seq:02d}.png",
        source="inline",
        source_path=pending_path,
        missing_reason="unsupported or empty image_url",
    )


def parse_user_message(content: list[Any]) -> tuple[str, str, list[RawAttachment]] | None:
    """Parse a Codex user response_item. Returns (user_text, raw_text, attachments) or None."""
    text_parts: list[str] = []
    attachments: list[RawAttachment] = []
    pending_image_path: str | None = None

    for item in content:
        if not isinstance(item, dict):
            continue
        ctype = item.get("type")
        if ctype in ("input_text", "text"):
            txt = item.get("text") or ""
            if IMAGE_OPEN_TAG_RE.match(txt):
                path_m = IMAGE_PATH_ATTR_RE.search(txt)
                pending_image_path = path_m.group(1) if path_m else None
                continue
            if IMAGE_CLOSE_TAG_RE.match(txt):
                pending_image_path = None
                continue
            if txt.strip():
                text_parts.append(txt)
        elif ctype == "input_image":
            attachments.append(
                decode_input_image(
                    str(item.get("image_url") or ""),
                    pending_image_path,
                    len(attachments) + 1,
                )
            )
            pending_image_path = None

    raw_text = "\n".join(text_parts).strip()
    if not raw_text and not attachments:
        return None
    if not attachments and INJECTED_TAG_RE.match(raw_text):
        return None

    user_text = unwrap_user_request(raw_text)
    return user_text, raw_text, attachments


def extract_assistant_text(content: list[Any]) -> str:
    parts: list[str] = []
    for item in content:
        if not isinstance(item, dict):
            continue
        if item.get("type") in ("output_text", "text"):
            txt = (item.get("text") or "").strip()
            if txt:
                parts.append(txt)
    return "\n\n".join(parts)


def parse_rollout_file(
    path: Path,
    include_commentary: bool = False,
) -> tuple[dict[str, Any], list[RawTurn]]:
    """Parse a Codex rollout JSONL file into (session_meta, raw_turns)."""
    meta: dict[str, Any] = {}
    raw_turns: list[RawTurn] = []
    cur: RawTurn | None = None
    current_model = ""

    with path.open("r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue

            etype = entry.get("type")
            payload = entry.get("payload")
            if not isinstance(payload, dict):
                continue

            if etype == "session_meta" and not meta:
                meta = payload
            elif etype == "turn_context":
                model = payload.get("model")
                if isinstance(model, str) and model:
                    current_model = model
            elif etype == "response_item" and payload.get("type") == "message":
                cur = _handle_message_item(
                    entry, payload, raw_turns, cur, current_model, include_commentary
                )

    return meta, raw_turns


def _handle_message_item(
    entry: dict[str, Any],
    payload: dict[str, Any],
    raw_turns: list[RawTurn],
    cur: RawTurn | None,
    current_model: str,
    include_commentary: bool,
) -> RawTurn | None:
    role = payload.get("role")
    content = payload.get("content") or []
    timestamp = str(entry.get("timestamp") or "")

    if role == "user":
        parsed = parse_user_message(content)
        if parsed is None:
            return cur
        user_text, raw_text, attachments = parsed
        turn = RawTurn(
            raw_turn=len(raw_turns) + 1,
            user_time=timestamp,
            user_text=user_text,
            attachments=attachments,
            raw_user_text=raw_text,
        )
        raw_turns.append(turn)
        return turn

    if role == "assistant" and cur is not None:
        phase = payload.get("phase")
        if not include_commentary and phase == "commentary":
            return cur
        txt = extract_assistant_text(content)
        if txt:
            item: dict[str, Any] = {"time": timestamp, "model": current_model, "text": txt}
            if isinstance(phase, str) and phase:
                item["phase"] = phase
            cur.assistant.append(item)
    return cur


def summarize_rollout_file(
    path: Path,
    index: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    sid = extract_id_from_filename(path)
    cwd = ""
    originator = ""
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
                payload = obj.get("payload")
                if not isinstance(payload, dict):
                    continue
                if etype == "session_meta" and not cwd:
                    sid = str(payload.get("id") or sid).strip().lower()
                    cwd = str(payload.get("cwd") or "")
                    originator = str(payload.get("originator") or "")
                elif (
                    etype == "response_item"
                    and payload.get("type") == "message"
                    and payload.get("role") == "user"
                ):
                    parsed = parse_user_message(payload.get("content") or [])
                    if parsed is None:
                        continue
                    user_turns += 1
                    if not first_prompt:
                        first_prompt = parsed[0].replace("\n", " ")[:100]
    except Exception:
        return None

    idx_entry = index.get(sid) or {}
    title = str(idx_entry.get("thread_name") or "").strip() or first_prompt
    mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC).isoformat()
    return {
        "id": sid,
        "title": title,
        "cwd": cwd,
        "originator": originator,
        "updated": mtime,
        "raw_turns": user_turns,
        "first_prompt": first_prompt,
        "transcript_path": str(path),
    }


def list_conversations(codex_dir: Path, limit: int = 200) -> list[dict[str, Any]]:
    if not codex_dir.is_dir():
        return []
    index = load_session_index(codex_dir)
    results: list[dict[str, Any]] = []
    for path in iter_rollout_files(codex_dir):
        summary = summarize_rollout_file(path, index)
        if summary is not None:
            results.append(summary)
    results.sort(key=lambda x: x["updated"], reverse=True)
    return results[:limit]


def resolve_rollout(
    session_id: str | None,
    title: str | None,
    transcript: Path | None,
    codex_dir: Path,
) -> tuple[Path | None, list[dict[str, Any]] | None]:
    if transcript is not None:
        return transcript.expanduser().resolve(), None
    if session_id:
        found = find_rollout_by_id(codex_dir, session_id)
        if found is None:
            raise FileNotFoundError(f"Codex session not found: {session_id}")
        return found, None
    if title:
        query = title.strip().lower()
        matches = [
            c
            for c in list_conversations(codex_dir)
            if query in (c.get("title") or "").lower()
            or query in (c.get("first_prompt") or "").lower()
        ]
        if not matches:
            raise FileNotFoundError(f"no Codex session title matches: {title}")
        if len(matches) > 1:
            return None, matches
        return Path(matches[0]["transcript_path"]), None
    raise ValueError("Specify --list, --conversation <id>, --title <query>, or --transcript <path>.")


def extract_conversation(
    session_id: str | None,
    title: str | None,
    transcript: Path | None,
    codex_dir: Path,
    include_commentary: bool = False,
) -> tuple[ExtractedConversation | None, list[dict[str, Any]] | None]:
    """Extract a Codex session. Returns (conversation, None) or (None, candidates)."""
    tpath, candidates = resolve_rollout(session_id, title, transcript, codex_dir)
    if candidates is not None:
        return None, candidates
    assert tpath is not None
    if not tpath.is_file():
        raise FileNotFoundError(f"Codex rollout transcript not found: {tpath}")

    meta, raw_turns = parse_rollout_file(tpath, include_commentary=include_commentary)
    cid = str(meta.get("id") or session_id or extract_id_from_filename(tpath)).strip()

    index = load_session_index(codex_dir)
    thread_name = str((index.get(cid.lower()) or {}).get("thread_name") or "").strip()
    suggested = sanitize_filename(thread_name) if thread_name else ""

    conv_meta: dict[str, Any] = {
        "id": cid,
        "title": thread_name,
        "cwd": str(meta.get("cwd") or ""),
        "originator": str(meta.get("originator") or ""),
        "cli_version": str(meta.get("cli_version") or ""),
        "transcript_path": str(tpath),
        "created": raw_turns[0].user_time if raw_turns else str(meta.get("timestamp") or ""),
        "updated": raw_turns[-1].user_time if raw_turns else "",
    }
    return (
        ExtractedConversation(
            source="codex",
            conv_id=cid,
            metadata=conv_meta,
            raw_turns=raw_turns,
            suggested_name=suggested,
        ),
        None,
    )
