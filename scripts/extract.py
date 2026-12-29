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
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import urlparse
from urllib.request import url2pathname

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

USER_REQUEST_RE = re.compile(r"<USER_REQUEST>\s*\n?(.*?)\n?\s*</USER_REQUEST>", re.S)
LOCAL_TIME_RE = re.compile(r"The current local time is:\s*([0-9T:+\-\.Z]+)")
LEADING_TAG_RE = re.compile(r"^\s*\[([A-Za-z0-9_\-]+)\]")
TURN_ANCHOR_RE = re.compile(r'<a id="turn-(\d+)"></a>')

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


def parse_turn_spec(spec: Optional[str]) -> Set[int]:
    result: Set[int] = set()
    if not spec:
        return result
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            lo_s, hi_s = part.split("-", 1)
            lo, hi = int(lo_s.strip()), int(hi_s.strip())
            for n in range(min(lo, hi), max(lo, hi) + 1):
                result.add(n)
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


def parse_user_input(raw_content: str, created_at: str) -> Tuple[str, str, List[str]]:
    """Extract (user_text, timestamp, referenced_paths) from USER_INPUT content."""
    m = USER_REQUEST_RE.search(raw_content)
    user_text = m.group(1).strip() if m else raw_content.strip()

    ts_m = LOCAL_TIME_RE.search(raw_content)
    timestamp = ts_m.group(1).rstrip(".") if ts_m else created_at

    # Detect local paths from @[...] mentions that point to media/attachments
    ref_paths: List[str] = []
    for pm in re.finditer(r"@\[([^\]]+)\]", user_text):
        candidate = pm.group(1).strip()
        if os.path.isabs(candidate) and Path(candidate).is_file():
            ext = Path(candidate).suffix.lower()
            if ext in IMAGE_EXTS or ext in {".pdf", ".html", ".htm", ".csv", ".txt"}:
                if candidate not in ref_paths:
                    ref_paths.append(candidate)

    return user_text, timestamp, ref_paths


def check_exclusion(
    user_text: str,
    exclude_tags: Set[str],
    auto_exclude: bool,
) -> Optional[str]:
    """Return exclusion reason string if turn should be excluded, else None."""
    # 1. Leading exclusion tag like [nolog], [meta], etc.
    tag_m = LEADING_TAG_RE.match(user_text)
    if tag_m:
        if normalize_tag(tag_m.group(1)) in exclude_tags:
            return "tag:" + tag_m.group(1)

    if not auto_exclude:
        return None

    # Only run heuristics on relatively short prompts (avoid false positives on long discussions)
    compact = re.sub(r"\s+", " ", user_text).strip()
    if len(compact) <= 220:
        for pat in ARCHIVE_REQUEST_PATTERNS:
            if re.search(pat, compact, re.I):
                return "archive-request"
        for pat in META_TURN_PATTERNS:
            if re.search(pat, compact, re.I):
                return "meta"

    return None


def load_jsonl_with_full(transcript_path: Path) -> List[Dict[str, Any]]:
    """Load transcript.jsonl, consulting transcript_full.jsonl only for truncated lines."""
    full_path = transcript_path.parent / "transcript_full.jsonl"
    full_lines: Optional[List[str]] = None

    entries: List[Dict[str, Any]] = []
    with transcript_path.open("r", encoding="utf-8") as f:
        for idx, line in enumerate(f):
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            tf = obj.get("truncated_fields") or []
            if "content" in tf and full_path.is_file():
                if full_lines is None:
                    with full_path.open("r", encoding="utf-8") as ff:
                        full_lines = ff.readlines()
                if idx < len(full_lines):
                    try:
                        full_obj = json.loads(full_lines[idx])
                        if "content" in full_obj:
                            obj["content"] = full_obj["content"]
                    except json.JSONDecodeError:
                        pass
            entries.append(obj)
    return entries


def find_existing_archive(out_dir: Path, conv_id: str) -> Tuple[Optional[str], int]:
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
) -> Dict[str, Any]:
    """Copy attachment to files_dir (deduplicating identical content) and return metadata."""
    ext = src_path.suffix.lower()
    kind = "image" if ext in IMAGE_EXTS else "file"
    info: Dict[str, Any] = {
        "name": src_path.name,
        "source_path": str(src_path),
        "kind": kind,
        "missing": False,
    }

    if not src_path.is_file():
        info["missing"] = True
        return info

    safe_name = sanitize_filename(src_path.stem, max_len=50) + ext
    dest_name = "turn_%03d_%02d_%s" % (turn_num, seq, safe_name)
    dest_path = files_dir / dest_name
    info["saved_as"] = "%s/%s" % (files_dir.name, dest_name)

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


def list_conversations(brain_dir: Path) -> List[Dict[str, Any]]:
    results: List[Dict[str, Any]] = []
    if not brain_dir.is_dir():
        return results
    for conv_dir in sorted(brain_dir.iterdir()):
        tpath = conv_dir / ".system_generated" / "logs" / "transcript.jsonl"
        if not tpath.is_file():
            continue
        first_prompt = ""
        user_turns = 0
        try:
            with tpath.open("r", encoding="utf-8") as f:
                for line in f:
                    obj = json.loads(line)
                    if obj.get("type") == "USER_INPUT":
                        user_turns += 1
                        if not first_prompt:
                            ut, _, _ = parse_user_input(obj.get("content", ""), "")
                            first_prompt = ut.replace("\n", " ")[:100]
        except Exception:
            continue
        mtime = datetime.fromtimestamp(tpath.stat().st_mtime, tz=timezone.utc).isoformat()
        results.append(
            {
                "id": conv_dir.name,
                "updated": mtime,
                "raw_turns": user_turns,
                "first_prompt": first_prompt,
                "transcript_path": str(tpath),
            }
        )
    results.sort(key=lambda x: x["updated"], reverse=True)
    return results


def main(argv: Optional[List[str]] = None) -> int:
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
    args = parser.parse_args(argv)

    if args.list:
        payload: Any = {"source": "antigravity", "conversations": list_conversations(args.brain_dir)}
        text = json.dumps(payload, ensure_ascii=False, indent=2 if args.pretty else None)
        if args.output:
            args.output.write_text(text + "\n", encoding="utf-8")
        else:
            print(text)
        return 0

    if args.transcript:
        tpath = args.transcript.expanduser().resolve()
        conv_id = args.conversation or tpath.parents[2].name
    elif args.conversation:
        conv_id = args.conversation.strip()
        tpath = args.brain_dir / conv_id / ".system_generated" / "logs" / "transcript.jsonl"
    else:
        parser.error("Specify --list, --conversation <id>, or --transcript <path>.")

    if not tpath.is_file():
        print("Error: transcript not found: %s" % tpath, file=sys.stderr)
        return 1

    entries = load_jsonl_with_full(tpath)

    # Group into raw turns
    raw_turns: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, Any]] = None
    for e in entries:
        etype = e.get("type")
        if etype == "USER_INPUT":
            if cur is not None:
                raw_turns.append(cur)
            utext, uts, refs = parse_user_input(e.get("content") or "", e.get("created_at") or "")
            # Also collect any structured media/attachments fields if present
            for field in ("media", "images", "attachments"):
                val = e.get(field)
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
            cur = {
                "raw_turn": len(raw_turns) + 1,
                "user_time": uts,
                "user_text": utext,
                "ref_paths": refs,
                "assistant": [],
            }
        elif etype == "PLANNER_RESPONSE" and cur is not None:
            txt = (e.get("content") or "").strip()
            if txt:
                cur["assistant"].append(
                    {
                        "time": e.get("created_at") or "",
                        "model": e.get("model") or "",
                        "text": txt,
                    }
                )
    if cur is not None:
        raw_turns.append(cur)

    # Apply exclusions
    exclude_tags = {normalize_tag(t) for t in DEFAULT_EXCLUDE_TAGS}
    exclude_tags.update(normalize_tag(t) for t in args.exclude_tag)
    explicit_excl = parse_turn_spec(args.exclude_turn)
    explicit_incl = parse_turn_spec(args.include_turn)

    excluded: List[Dict[str, Any]] = []
    kept: List[Dict[str, Any]] = []
    for rt in raw_turns:
        rn = rt["raw_turn"]
        reason: Optional[str] = None
        if rn in explicit_incl:
            reason = None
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

    # Detect existing archive
    out_dir = args.out_dir.expanduser().resolve()
    existing_name, existing_last_turn = find_existing_archive(out_dir, conv_id)
    if args.chat_name:
        chat_name = args.chat_name
        full_md = out_dir / ("%s_full.md" % chat_name)
        if full_md.is_file():
            turn_nums = [int(n) for n in TURN_ANCHOR_RE.findall(full_md.read_text(encoding="utf-8"))]
            existing_last_turn = max(turn_nums) if turn_nums else 0
    elif existing_name:
        chat_name = existing_name
    else:
        first_txt = kept[0]["user_text"] if kept else conv_id[:8]
        date_prefix = (kept[0]["user_time"][:10] if kept and kept[0]["user_time"] else datetime.now().strftime("%Y-%m-%d"))
        slug = sanitize_filename(first_txt, max_len=40) or conv_id[:8]
        chat_name = "%s_%s" % (date_prefix, slug)

    full_md = out_dir / ("%s_full.md" % chat_name)
    summary_md = out_dir / ("%s_summary.md" % chat_name)
    files_dir = out_dir / ("%s_files" % chat_name)
    since_turn = args.since_turn if args.since_turn is not None else existing_last_turn

    copied_files = 0
    missing_files = 0
    returned_turns: List[Dict[str, Any]] = []
    for rt in kept:
        if rt["turn"] <= since_turn:
            continue
        attachments: List[Dict[str, Any]] = []
        for seq, p_str in enumerate(rt["ref_paths"], 1):
            att = copy_attachment(Path(p_str), files_dir, rt["turn"], seq, args.no_copy)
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

    created = kept[0]["user_time"] if kept else ""
    updated = kept[-1]["user_time"] if kept else ""

    result = {
        "source": "antigravity",
        "conversation": {
            "id": conv_id,
            "transcript_path": str(tpath),
            "created": created,
            "updated": updated,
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

    text = json.dumps(result, ensure_ascii=False, indent=2 if args.pretty else None)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
