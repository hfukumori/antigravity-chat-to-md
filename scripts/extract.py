#!/usr/bin/env python3
"""Extract Antigravity conversation transcripts into agent-agnostic JSON.

Zero external dependencies (Python 3.9+ standard library only).
Handles JSONL parsing (with transcript_full.jsonl fallback for truncated
fields), exclusion-tag / meta-turn filtering, incremental turn detection,
and attachment copying.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from urllib.request import url2pathname

try:
    from datetime import UTC
except ImportError:  # Python < 3.11
    from datetime import timedelta, timezone

    UTC = timezone(timedelta(0))

DEFAULT_EXCLUDE_TAGS = {
    "nolog",
    "meta",
    "noarchive",
    "skip",
    "ignore",
    "offrecord",
    "logoff",
    "private",
}

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg"}
DOC_EXTS = {".pdf", ".html", ".htm", ".csv", ".txt"}

USER_REQUEST_RE = re.compile(r"<USER_REQUEST>\s*\n?(.*?)\n?\s*</USER_REQUEST>", re.S)
LOCAL_TIME_RE = re.compile(r"The current local time is:\s*([0-9T:+\-\.Z]+)")
LEADING_TAG_RE = re.compile(r"^\s*\[([A-Za-z0-9_\-]+)\]")
TURN_ANCHOR_RE = re.compile(r'<a id="turn-(\d+)"></a>')
MENTION_RE = re.compile(r"@\[([^\]]+)\]")

ARCHIVE_REQUEST_PATTERNS = [
    # English
    r"\b(export|archive|convert|save)\b.{0,40}\b(this\s+)?(chat|conversation|transcript|log)\b.{0,30}\b(to\s+)?(markdown|md)\b",
    r"\b(create|update|refresh|generate)\b.{0,30}(_full\.md|_summary\.md)",
    r"(?:^|\s)/chat-to-md\b",
    r"\b(run|execute|use)\s+chat-to-md\b",
    # Japanese
    r"(この)?(チャット|会話|チャットログ|chat\s*log|ログ).{0,25}(markdown|md|マークダウン)(化|に変換|にして|出力|保存)",
    r"(この)?(チャット|会話).{0,15}アーカイブ(して|化)",
    r"(_full\.md|_summary\.md).{0,20}(作|作成|更新|追記)",
]

META_TURN_PATTERNS = [
    r"(保存対象|アーカイブ対象|ログ対象).{0,15}(外|除外|しない|含めない)",
    r"(このターン|この発言|メタ発言).{0,15}(除外|省いて|含めない)",
    r"\b(exclude|omit|skip)\b.{0,25}\b(this\s+turn|this\s+message|from\s+(the\s+)?(archive|log))\b",
]


def default_brain_dir() -> Path:
    return Path.home() / ".gemini" / "antigravity" / "brain"


def normalize_tag(tag: str) -> str:
    return re.sub(r"[-_]", "", tag.strip().lower())


def parse_turn_spec(spec: str | None) -> set[int]:
    result: set[int] = set()
    if not spec:
        return result
    for raw_part in spec.split(","):
        part = raw_part.strip()
        if not part:
            continue
        if "-" in part:
            lo_s, hi_s = part.split("-", 1)
            lo, hi = int(lo_s.strip()), int(hi_s.strip())
            result.update(range(min(lo, hi), max(lo, hi) + 1))
        else:
            result.add(int(part))
    return result


def sanitize_filename(name: str, max_len: int = 80) -> str:
    cleaned = re.sub(r'[/\\:*?"<>|\r\n\t]+', "_", name)
    cleaned = re.sub(r"\s+", "_", cleaned)
    cleaned = re.sub(r"_+", "_", cleaned)
    cleaned = cleaned.strip(" ._")
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip(" ._")
    return cleaned


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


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


def check_exclusion(
    user_text: str,
    exclude_tags: set[str],
    auto_exclude: bool,
) -> str | None:
    """Return exclusion reason string if turn should be excluded, else None."""
    tag_m = LEADING_TAG_RE.match(user_text)
    if tag_m and normalize_tag(tag_m.group(1)) in exclude_tags:
        return f"tag:{tag_m.group(1)}"

    if not auto_exclude:
        return None

    compact = re.sub(r"\s+", " ", user_text).strip()
    if len(compact) > 220:
        return None

    for pat in ARCHIVE_REQUEST_PATTERNS:
        if re.search(pat, compact, re.I):
            return "archive-request"
    for pat in META_TURN_PATTERNS:
        if re.search(pat, compact, re.I):
            return "meta"
    return None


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


def restore_truncated_content(obj: dict[str, Any], full_lines: list[str], idx: int) -> None:
    if idx >= len(full_lines):
        return
    try:
        full_obj = json.loads(full_lines[idx])
    except json.JSONDecodeError:
        return
    if "content" in full_obj:
        obj["content"] = full_obj["content"]


def find_existing_archive(out_dir: Path, conv_id: str) -> tuple[str | None, int]:
    """Scan out_dir/*_full.md for matching Conversation ID. Return (chat_name, last_turn)."""
    if not out_dir.is_dir():
        return None, 0
    for md in sorted(out_dir.glob("*_full.md")):
        try:
            text = md.read_text(encoding="utf-8")
        except OSError:
            continue
        if conv_id and conv_id in text[:2000]:
            chat_name = md.name[: -len("_full.md")]
            turn_nums = [int(n) for n in TURN_ANCHOR_RE.findall(text)]
            return chat_name, (max(turn_nums) if turn_nums else 0)
    return None, 0


def copy_attachment(
    src_path: Path,
    files_dir: Path,
    turn_num: int,
    seq: int,
    no_copy: bool,
) -> dict[str, Any]:
    """Copy attachment to files_dir (deduplicating identical content) and return metadata."""
    ext = src_path.suffix.lower()
    kind = "image" if ext in IMAGE_EXTS else "file"
    info: dict[str, Any] = {
        "name": src_path.name,
        "source_path": str(src_path),
        "kind": kind,
        "missing": False,
    }

    if not src_path.is_file():
        info["missing"] = True
        return info

    safe_name = sanitize_filename(src_path.stem, max_len=50) + ext
    dest_name = f"turn_{turn_num:03d}_{seq:02d}_{safe_name}"
    dest_path = files_dir / dest_name
    info["saved_as"] = f"{files_dir.name}/{dest_name}"

    if no_copy:
        info["action"] = "skipped"
        return info

    files_dir.mkdir(parents=True, exist_ok=True)
    if dest_path.is_file() and file_sha256(dest_path) == file_sha256(src_path):
        info["action"] = "unchanged"
    else:
        shutil.copy2(src_path, dest_path)
        info["action"] = "copied"
    return info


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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Extract Antigravity conversation transcripts to structured JSON."
    )
    parser.add_argument("--list", action="store_true", help="List local conversations")
    parser.add_argument("--brain-dir", type=Path, default=default_brain_dir())
    parser.add_argument("--conversation", help="Conversation ID")
    parser.add_argument("--transcript", type=Path, help="Direct path to transcript.jsonl")
    parser.add_argument("--out-dir", type=Path, default=Path("./chats"))
    parser.add_argument("--chat-name", help="Archive base name (without _full.md)")
    parser.add_argument("--since-turn", type=int, default=None, help="Only return turns > N")
    parser.add_argument("--exclude-turn", help="Extra raw_turn numbers/ranges to exclude (e.g. 4,7-8)")
    parser.add_argument("--include-turn", help="raw_turn numbers/ranges to force-include")
    parser.add_argument("--exclude-tag", action="append", default=[], help="Extra exclusion tag")
    parser.add_argument("--no-auto-exclude", action="store_true", help="Disable heuristic auto-exclusion")
    parser.add_argument("--no-copy", action="store_true", help="Do not copy attachments")
    parser.add_argument("-o", "--output", type=Path, help="Write JSON output to file")
    parser.add_argument("--pretty", action="store_true", help="Pretty-print JSON")
    return parser


def resolve_transcript(
    args: argparse.Namespace, parser: argparse.ArgumentParser
) -> tuple[str, Path]:
    if args.transcript:
        tpath = args.transcript.expanduser().resolve()
        conv_id = args.conversation or tpath.parents[2].name
        return conv_id, tpath
    if args.conversation:
        conv_id = args.conversation.strip()
        tpath = args.brain_dir / conv_id / ".system_generated" / "logs" / "transcript.jsonl"
        return conv_id, tpath
    parser.error("Specify --list, --conversation <id>, or --transcript <path>.")
    raise AssertionError("unreachable")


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


def group_raw_turns(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    raw_turns: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    for entry in entries:
        etype = entry.get("type")
        if etype == "USER_INPUT":
            if cur is not None:
                raw_turns.append(cur)
            utext, uts, refs = parse_user_input(
                entry.get("content") or "", entry.get("created_at") or ""
            )
            collect_structured_media(entry, refs)
            cur = {
                "raw_turn": len(raw_turns) + 1,
                "user_time": uts,
                "user_text": utext,
                "ref_paths": refs,
                "assistant": [],
            }
        elif etype == "PLANNER_RESPONSE" and cur is not None:
            txt = (entry.get("content") or "").strip()
            if txt:
                cur["assistant"].append(
                    {
                        "time": entry.get("created_at") or "",
                        "model": entry.get("model") or "",
                        "text": txt,
                    }
                )
    if cur is not None:
        raw_turns.append(cur)
    return raw_turns


def filter_turns(
    raw_turns: list[dict[str, Any]], args: argparse.Namespace
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    exclude_tags = {normalize_tag(t) for t in DEFAULT_EXCLUDE_TAGS}
    exclude_tags.update(normalize_tag(t) for t in args.exclude_tag)
    explicit_excl = parse_turn_spec(args.exclude_turn)
    explicit_incl = parse_turn_spec(args.include_turn)

    excluded: list[dict[str, Any]] = []
    kept: list[dict[str, Any]] = []
    for rt in raw_turns:
        rn = rt["raw_turn"]
        if rn in explicit_incl:
            reason: str | None = None
        elif rn in explicit_excl:
            reason = "explicit"
        else:
            reason = check_exclusion(rt["user_text"], exclude_tags, not args.no_auto_exclude)

        if reason:
            excluded.append(
                {
                    "raw_turn": rn,
                    "user_time": rt["user_time"],
                    "reason": reason,
                    "preview": rt["user_text"].replace("\n", " ")[:120],
                }
            )
        else:
            rt["turn"] = len(kept) + 1
            kept.append(rt)
    return kept, excluded


def resolve_archive_name(
    args: argparse.Namespace,
    out_dir: Path,
    conv_id: str,
    kept: list[dict[str, Any]],
) -> tuple[str, int]:
    existing_name, existing_last_turn = find_existing_archive(out_dir, conv_id)
    if args.chat_name:
        chat_name = args.chat_name
        full_md = out_dir / f"{chat_name}_full.md"
        if full_md.is_file():
            turn_nums = [int(n) for n in TURN_ANCHOR_RE.findall(full_md.read_text(encoding="utf-8"))]
            existing_last_turn = max(turn_nums) if turn_nums else 0
        return chat_name, existing_last_turn
    if existing_name:
        return existing_name, existing_last_turn

    first_txt = kept[0]["user_text"] if kept else conv_id[:8]
    date_prefix = (
        kept[0]["user_time"][:10]
        if kept and kept[0]["user_time"]
        else datetime.now().strftime("%Y-%m-%d")
    )
    slug = sanitize_filename(first_txt, max_len=40) or conv_id[:8]
    return f"{date_prefix}_{slug}", existing_last_turn


def collect_returned_turns(
    kept: list[dict[str, Any]],
    since_turn: int,
    files_dir: Path,
    no_copy: bool,
) -> tuple[list[dict[str, Any]], int, int]:
    copied_files = 0
    missing_files = 0
    returned_turns: list[dict[str, Any]] = []
    for rt in kept:
        if rt["turn"] <= since_turn:
            continue
        attachments: list[dict[str, Any]] = []
        for seq, p_str in enumerate(rt["ref_paths"], 1):
            att = copy_attachment(Path(p_str), files_dir, rt["turn"], seq, no_copy)
            if att.get("missing"):
                missing_files += 1
            elif att.get("action") == "copied":
                copied_files += 1
            attachments.append(att)

        returned_turns.append(
            {
                "turn": rt["turn"],
                "raw_turn": rt["raw_turn"],
                "user_time": rt["user_time"],
                "user_text": rt["user_text"],
                "attachments": attachments,
                "assistant": rt["assistant"],
            }
        )
    return returned_turns, copied_files, missing_files


def write_json_output(payload: Any, output: Path | None, pretty: bool) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2 if pretty else None)
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.list:
        payload: Any = {"source": "antigravity", "conversations": list_conversations(args.brain_dir)}
        write_json_output(payload, args.output, args.pretty)
        return 0

    conv_id, tpath = resolve_transcript(args, parser)
    if not tpath.is_file():
        print(f"Error: transcript not found: {tpath}", file=sys.stderr)
        return 1

    raw_turns = group_raw_turns(load_jsonl_with_full(tpath))
    kept, excluded = filter_turns(raw_turns, args)

    out_dir = args.out_dir.expanduser().resolve()
    chat_name, existing_last_turn = resolve_archive_name(args, out_dir, conv_id, kept)
    full_md = out_dir / f"{chat_name}_full.md"
    summary_md = out_dir / f"{chat_name}_summary.md"
    files_dir = out_dir / f"{chat_name}_files"
    since_turn = args.since_turn if args.since_turn is not None else existing_last_turn

    returned_turns, copied_files, missing_files = collect_returned_turns(
        kept, since_turn, files_dir, args.no_copy
    )

    result = {
        "source": "antigravity",
        "conversation": {
            "id": conv_id,
            "transcript_path": str(tpath),
            "created": kept[0]["user_time"] if kept else "",
            "updated": kept[-1]["user_time"] if kept else "",
        },
        "archive": {
            "out_dir": str(out_dir),
            "chat_name": chat_name,
            "full_md": str(full_md),
            "summary_md": str(summary_md),
            "files_dir": str(files_dir),
            "full_md_exists": full_md.is_file(),
            "existing_last_turn": existing_last_turn,
            "since_turn": since_turn,
            "total_turns": len(kept),
            "total_raw_turns": len(raw_turns),
            "excluded_turns": len(excluded),
            "returned_turns": len(returned_turns),
            "copied_files": copied_files,
            "missing_files": missing_files,
        },
        "excluded": excluded,
        "turns": returned_turns,
    }
    write_json_output(result, args.output, args.pretty)
    return 0


if __name__ == "__main__":
    sys.exit(main())
