#!/usr/bin/env python3
"""Extract Antigravity, OpenCode, Codex, or Claude Code transcripts into agent-agnostic JSON.

Zero external dependencies (Python 3.9+ standard library only).
Handles source-specific extraction via adapters in scripts/sources/,
exclusion-tag / meta-turn filtering, incremental turn detection
(including open last-turn detection), and attachment copying.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import mimetypes
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

# Ensure sibling scripts/sources package is importable regardless of cwd.
_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from markdown_utils import normalize_latex_delimiters  # noqa: E402
from sources import (  # noqa: E402
    IMAGE_EXTS,
    ExtractedConversation,
    RawAttachment,
    RawTurn,
    guess_ext,
    sanitize_filename,
)
from sources import antigravity as ag_source  # noqa: E402
from sources import claude as claude_source  # noqa: E402
from sources import codex as codex_source  # noqa: E402
from sources import opencode as oc_source  # noqa: E402

AGENT_LABELS = {
    "antigravity": "Antigravity",
    "opencode": "OpenCode",
    "codex": "Codex",
    "claude": "Claude Code",
}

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

LEADING_TAGS_RE = re.compile(r"^\s*((?:\[[^\[\]\n]{1,32}\]\s*)+)")
TAG_RE = re.compile(r"\[([^\[\]\n]{1,32})\]")
TURN_ANCHOR_RE = re.compile(r'<a\s+id="turn-(\d+)"\s*>\s*</a>')
ASSISTANT_HEADING_RE = re.compile(r"^#{2,4}\s*Turn\s+\d+\s*[—\-–:]\s*Assistant", re.M)

ARCHIVE_REQUEST_PATTERNS = [
    # English
    r"\b(export|archive|convert|save)\b.{0,40}\b(this\s+)?(chat|conversation|session|transcript|log)\b.{0,30}\b(to\s+)?(markdown|md|archive)\b",
    r"\b(create|update|refresh|generate)\b.{0,30}(_full\.md|_summary\.md)",
    r"(?:^|\s)/chat-to-md\b",
    r"\b(run|execute|use)\s+chat-to-md\b",
    # Japanese
    r"(この)?(チャット|会話|セッション|チャットログ|chat\s*log|ログ).{0,25}(markdown|md|マークダウン)(化|に変換|にして|出力|保存)",
    r"(この)?(チャット|会話|セッション).{0,15}アーカイブ(して|化)",
    r"(_full\.md|_summary\.md).{0,20}(作|作成|更新|追記)",
]

META_TURN_PATTERNS = [
    r"(保存対象|アーカイブ対象|ログ対象).{0,15}(外|除外|しない|含めない)",
    r"(このターン|この発言|メタ発言).{0,15}(除外|省いて|含めない)",
    r"\b(exclude|omit|skip)\b.{0,25}\b(this\s+turn|this\s+message|from\s+(the\s+)?(archive|log))\b",
]


def normalize_tag(tag: str) -> str:
    return re.sub(r"[\s\-_]+", "", tag.strip().lower())


def leading_tags(text: str) -> list[str]:
    m = LEADING_TAGS_RE.match(text or "")
    if not m:
        return []
    return [t.group(1).strip() for t in TAG_RE.finditer(m.group(1))]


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


def check_exclusion(
    user_text: str,
    raw_user_text: str,
    exclude_tags: set[str],
    auto_exclude: bool,
) -> str | None:
    """Return exclusion reason string if turn should be excluded, else None."""
    for candidate in (user_text, raw_user_text):
        for tag in leading_tags(candidate):
            if normalize_tag(tag) in exclude_tags:
                return f"tag:{tag}"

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


def analyze_full_md(full_md: Path) -> tuple[int, bool]:
    """Return (last_turn, last_turn_open) for an existing _full.md file."""
    try:
        text = full_md.read_text(encoding="utf-8")
    except OSError:
        return 0, False
    matches = list(TURN_ANCHOR_RE.finditer(text))
    if not matches:
        return 0, False
    last_turn = int(matches[-1].group(1))
    tail = text[matches[-1].start() :]
    has_assistant = bool(ASSISTANT_HEADING_RE.search(tail)) or ("— Assistant" in tail)
    return last_turn, not has_assistant


def find_existing_archive(out_dir: Path, conv_id: str) -> tuple[str | None, int, bool]:
    """Scan out_dir/*_full.md for matching Conversation ID."""
    if not out_dir.is_dir():
        return None, 0, False
    for md in sorted(out_dir.glob("*_full.md")):
        try:
            head = md.read_text(encoding="utf-8")[:4000]
        except OSError:
            continue
        if conv_id and conv_id in head:
            chat_name = md.name[: -len("_full.md")]
            last_turn, is_open = analyze_full_md(md)
            return chat_name, last_turn, is_open
    return None, 0, False


def resolve_attachment_bytes(att: RawAttachment) -> tuple[bytes | None, str | None]:
    if att.data is not None:
        return att.data, None
    if att.source_path:
        p = Path(os.path.expanduser(att.source_path))
        if p.is_file():
            try:
                return p.read_bytes(), None
            except OSError as exc:
                return None, f"unreadable: {exc}"
        return None, "source path not found"
    return None, att.missing_reason or "data not available"


def build_dest_filename(
    name: str, mime: str, turn_num: int, seq: int, used_names: set[str]
) -> str:
    p = Path(name or "file")
    ext = p.suffix.lower() or guess_ext(mime, fallback="")
    stem = sanitize_filename(p.stem if p.suffix else p.name, max_len=50) or "file"
    candidate = f"{stem}{ext}"
    suffix = 1
    while candidate.lower() in used_names:
        candidate = f"{stem}_{suffix}{ext}"
        suffix += 1
    used_names.add(candidate.lower())
    return f"turn_{turn_num:03d}_{seq:02d}_{candidate}"


def save_attachment(
    att: RawAttachment,
    files_dir: Path,
    turn_num: int,
    seq: int,
    used_names: set[str],
    no_copy: bool,
) -> dict[str, Any]:
    """Save an attachment (path or inline bytes) into files_dir and return metadata."""
    mime = att.mime or mimetypes.guess_type(att.name or "")[0] or ""
    ext = Path(att.name or "").suffix.lower()
    kind = "image" if (mime.startswith("image/") or ext in IMAGE_EXTS) else "file"

    info: dict[str, Any] = {
        "name": att.name or "file",
        "kind": kind,
        "source": att.source,
        "missing": False,
    }
    if mime:
        info["mime"] = mime
    if att.source_path:
        info["source_path"] = att.source_path

    data, err = resolve_attachment_bytes(att)
    if data is None:
        info["missing"] = True
        if err:
            info["reason"] = err
        return info

    dest_name = build_dest_filename(att.name, mime, turn_num, seq, used_names)
    dest_path = files_dir / dest_name
    info["saved_as"] = f"{files_dir.name}/{dest_name}"
    if no_copy:
        info["action"] = "skipped"
        return info

    files_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(data).hexdigest()
    if dest_path.is_file() and hashlib.sha256(dest_path.read_bytes()).hexdigest() == digest:
        info["action"] = "unchanged"
    else:
        dest_path.write_bytes(data)
        info["action"] = "copied"
    return info


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Extract Antigravity, OpenCode, Codex, or Claude Code transcripts to JSON."
    )
    parser.add_argument(
        "--source",
        choices=("auto", "antigravity", "opencode", "codex", "claude"),
        default="auto",
        help="Transcript source adapter (default: auto)",
    )
    parser.add_argument("--list", action="store_true", help="List local conversations")
    parser.add_argument("--brain-dir", type=Path, default=ag_source.default_brain_dir())
    parser.add_argument("--db", type=Path, default=None, help="Path to OpenCode opencode.db")
    parser.add_argument(
        "--codex-dir",
        type=Path,
        default=None,
        help="Path to Codex home directory (default: $CODEX_HOME or ~/.codex)",
    )
    parser.add_argument(
        "--claude-dir",
        type=Path,
        default=None,
        help="Path to Claude Code config directory (default: $CLAUDE_CONFIG_DIR or ~/.claude)",
    )
    parser.add_argument(
        "--conversation",
        "--session",
        dest="conversation",
        help="Conversation or session ID",
    )
    parser.add_argument(
        "--title", help="Session title substring to search (OpenCode / Codex / Claude Code)"
    )
    parser.add_argument(
        "--transcript",
        type=Path,
        help="Direct path to Antigravity, Codex, or Claude Code JSONL transcript",
    )
    parser.add_argument("--out-dir", type=Path, default=Path("./chats"))
    parser.add_argument("--chat-name", help="Archive base name (without _full.md)")
    parser.add_argument("--since-turn", type=int, default=None, help="Only return turns > N")
    parser.add_argument("--exclude-turn", help="Extra raw_turn numbers/ranges to exclude (e.g. 4,7-8)")
    parser.add_argument("--include-turn", help="raw_turn numbers/ranges to force-include")
    parser.add_argument("--exclude-tag", action="append", default=[], help="Extra exclusion tag")
    parser.add_argument("--no-auto-exclude", action="store_true", help="Disable heuristic auto-exclusion")
    parser.add_argument(
        "--include-commentary",
        action="store_true",
        help="Include intermediate assistant commentary messages (default: final answers only)",
    )
    parser.add_argument("--no-copy", action="store_true", help="Do not copy attachments")
    parser.add_argument("-o", "--output", type=Path, help="Write JSON output to file")
    parser.add_argument("--pretty", action="store_true", help="Pretty-print JSON")
    return parser


def resolve_codex_dir(args: argparse.Namespace) -> Path:
    return (args.codex_dir or codex_source.default_codex_dir()).expanduser()


def resolve_claude_dir(args: argparse.Namespace) -> Path:
    return (args.claude_dir or claude_source.default_claude_dir()).expanduser()


def detect_source_from_transcript(tpath: Path) -> str:
    if codex_source.is_codex_transcript(tpath):
        return "codex"
    if claude_source.is_claude_transcript(tpath):
        return "claude"
    return "antigravity"


def detect_source_from_conversation(args: argparse.Namespace) -> str | None:
    conv = (args.conversation or "").strip()
    if not conv:
        return None
    if conv.startswith("ses_"):
        return "opencode"
    ag_path = args.brain_dir / conv / ".system_generated" / "logs" / "transcript.jsonl"
    if ag_path.is_file():
        return "antigravity"
    if codex_source.find_rollout_by_id(resolve_codex_dir(args), conv) is not None:
        return "codex"
    if claude_source.find_session_by_id(resolve_claude_dir(args), conv) is not None:
        return "claude"
    return None


def detect_source_from_environment(args: argparse.Namespace) -> str:
    candidates = [
        (oc_source.default_db_path().is_file(), "opencode"),
        ((resolve_codex_dir(args) / "sessions").is_dir(), "codex"),
        ((resolve_claude_dir(args) / "projects").is_dir(), "claude"),
    ]
    if args.title or not args.brain_dir.is_dir():
        for available, name in candidates:
            if available:
                return name
        if args.title:
            return "claude"
    return "antigravity"


def detect_source(args: argparse.Namespace) -> str:
    if args.source != "auto":
        return args.source
    if args.transcript is not None:
        return detect_source_from_transcript(args.transcript.expanduser())
    if args.db is not None:
        return "opencode"
    if args.codex_dir is not None:
        return "codex"
    if args.claude_dir is not None:
        return "claude"
    return detect_source_from_conversation(args) or detect_source_from_environment(args)


def filter_turns(
    raw_turns: list[RawTurn], args: argparse.Namespace
) -> tuple[list[tuple[int, RawTurn]], list[dict[str, Any]]]:
    exclude_tags = {normalize_tag(t) for t in DEFAULT_EXCLUDE_TAGS}
    exclude_tags.update(normalize_tag(t) for t in args.exclude_tag)
    explicit_excl = parse_turn_spec(args.exclude_turn)
    explicit_incl = parse_turn_spec(args.include_turn)

    excluded: list[dict[str, Any]] = []
    kept: list[tuple[int, RawTurn]] = []
    for rt in raw_turns:
        rn = rt.raw_turn
        if rn in explicit_incl:
            reason: str | None = None
        elif rn in explicit_excl:
            reason = "explicit"
        else:
            reason = check_exclusion(
                rt.user_text, rt.raw_user_text, exclude_tags, not args.no_auto_exclude
            )

        if reason:
            excluded.append(
                {
                    "raw_turn": rn,
                    "user_time": rt.user_time,
                    "reason": reason,
                    "preview": rt.user_text.replace("\n", " ")[:120],
                }
            )
        else:
            kept.append((len(kept) + 1, rt))
    return kept, excluded


def resolve_archive_name(
    args: argparse.Namespace,
    out_dir: Path,
    extracted: ExtractedConversation,
    kept: list[tuple[int, RawTurn]],
) -> tuple[str, int, bool]:
    existing_name, existing_last_turn, last_turn_open = find_existing_archive(
        out_dir, extracted.conv_id
    )
    if args.chat_name:
        raw_full = out_dir / f"{args.chat_name}_full.md"
        chat_name = args.chat_name if raw_full.is_file() else (sanitize_filename(args.chat_name) or args.chat_name)
        full_md = out_dir / f"{chat_name}_full.md"
        if full_md.is_file():
            existing_last_turn, last_turn_open = analyze_full_md(full_md)
        return chat_name, existing_last_turn, last_turn_open
    if existing_name:
        return existing_name, existing_last_turn, last_turn_open
    if extracted.suggested_name:
        return extracted.suggested_name, existing_last_turn, last_turn_open

    first_txt = kept[0][1].user_text if kept else extracted.conv_id[:8]
    date_prefix = (
        kept[0][1].user_time[:10]
        if kept and kept[0][1].user_time
        else datetime.now().strftime("%Y-%m-%d")
    )
    slug = sanitize_filename(first_txt, max_len=40) or extracted.conv_id[:8]
    return f"{date_prefix}_{slug}", existing_last_turn, last_turn_open


def collect_returned_turns(
    kept: list[tuple[int, RawTurn]],
    since_turn: int,
    files_dir: Path,
    no_copy: bool,
) -> tuple[list[dict[str, Any]], int, int]:
    copied_files = 0
    missing_files = 0
    returned_turns: list[dict[str, Any]] = []
    for turn_num, rt in kept:
        if turn_num <= since_turn:
            continue
        attachments: list[dict[str, Any]] = []
        used_names: set[str] = set()
        for seq, raw_att in enumerate(rt.attachments, 1):
            att = save_attachment(raw_att, files_dir, turn_num, seq, used_names, no_copy)
            if att.get("missing"):
                missing_files += 1
            elif att.get("action") == "copied":
                copied_files += 1
            attachments.append(att)

        normalized_assistant = [
            {**msg, "text": normalize_latex_delimiters(msg["text"])}
            if isinstance(msg.get("text"), str)
            else msg
            for msg in rt.assistant
        ]
        returned_turns.append(
            {
                "turn": turn_num,
                "raw_turn": rt.raw_turn,
                "user_time": rt.user_time,
                "user_text": normalize_latex_delimiters(rt.user_text),
                "attachments": attachments,
                "assistant": normalized_assistant,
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


def handle_list(source: str, args: argparse.Namespace) -> int:
    if source == "opencode":
        db_path = (args.db or oc_source.default_db_path()).expanduser()
        conversations = oc_source.list_conversations(db_path)
    elif source == "codex":
        conversations = codex_source.list_conversations(resolve_codex_dir(args))
    elif source == "claude":
        conversations = claude_source.list_conversations(resolve_claude_dir(args))
    else:
        conversations = ag_source.list_conversations(args.brain_dir)
    payload = {"source": source, "conversations": conversations}
    write_json_output(payload, args.output, args.pretty)
    return 0


def run_extraction(
    source: str, args: argparse.Namespace
) -> tuple[ExtractedConversation | None, list[dict[str, Any]] | None]:
    if source == "opencode":
        db_path = (args.db or oc_source.default_db_path()).expanduser()
        return oc_source.extract_conversation(
            args.conversation,
            args.title,
            db_path,
            include_commentary=args.include_commentary,
        )
    if source == "codex":
        return codex_source.extract_conversation(
            args.conversation,
            args.title,
            args.transcript,
            resolve_codex_dir(args),
            include_commentary=args.include_commentary,
        )
    if source == "claude":
        return claude_source.extract_conversation(
            args.conversation,
            args.title,
            args.transcript,
            resolve_claude_dir(args),
            include_commentary=args.include_commentary,
        )
    return (
        ag_source.extract_conversation(
            args.conversation,
            args.transcript,
            args.brain_dir,
            include_commentary=args.include_commentary,
        ),
        None,
    )


def collect_models(kept: list[tuple[int, RawTurn]], fallback_model: Any = None) -> list[str]:
    """Collect unique assistant model identifiers in order of first appearance."""
    models: list[str] = []
    seen: set[str] = set()
    for _, rt in kept:
        for msg in rt.assistant:
            model = str(msg.get("model") or "").strip()
            if model and model not in seen:
                seen.add(model)
                models.append(model)
    if not models and isinstance(fallback_model, str) and fallback_model.strip():
        models.append(fallback_model.strip())
    return models


def build_result_payload(
    extracted: ExtractedConversation,
    args: argparse.Namespace,
) -> dict[str, Any]:
    kept, excluded = filter_turns(extracted.raw_turns, args)
    out_dir = args.out_dir.expanduser().resolve()
    chat_name, existing_last_turn, last_turn_open = resolve_archive_name(
        args, out_dir, extracted, kept
    )
    full_md = out_dir / f"{chat_name}_full.md"
    summary_md = out_dir / f"{chat_name}_summary.md"
    files_dir = out_dir / f"{chat_name}_files"

    auto_since = (
        existing_last_turn - 1 if (existing_last_turn and last_turn_open) else existing_last_turn
    )
    since_turn = args.since_turn if args.since_turn is not None else auto_since
    returned_turns, copied_files, missing_files = collect_returned_turns(
        kept, since_turn, files_dir, args.no_copy
    )

    conv_meta = dict(extracted.metadata)
    conv_meta["agent"] = AGENT_LABELS.get(extracted.source, extracted.source)
    conv_meta["models"] = collect_models(kept, conv_meta.get("model"))
    if kept:
        conv_meta.setdefault("created", kept[0][1].user_time)
        conv_meta.setdefault("updated", kept[-1][1].user_time)

    return {
        "source": extracted.source,
        "conversation": conv_meta,
        "archive": {
            "out_dir": str(out_dir),
            "chat_name": chat_name,
            "full_md": str(full_md),
            "summary_md": str(summary_md),
            "files_dir": str(files_dir),
            "full_md_exists": full_md.is_file(),
            "existing_last_turn": existing_last_turn,
            "last_turn_open": last_turn_open,
            "since_turn": since_turn,
            "total_turns": len(kept),
            "total_raw_turns": len(extracted.raw_turns),
            "excluded_turns": len(excluded),
            "returned_turns": len(returned_turns),
            "copied_files": copied_files,
            "missing_files": missing_files,
        },
        "excluded": excluded,
        "turns": returned_turns,
    }


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    source = detect_source(args)

    if args.list:
        return handle_list(source, args)

    try:
        extracted, candidates = run_extraction(source, args)
    except ValueError as exc:
        parser.error(str(exc))
    except FileNotFoundError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if candidates is not None:
        payload = {
            "source": source,
            "error": "multiple_matches",
            "message": "Multiple sessions match the title query. Specify --conversation <id>.",
            "candidates": candidates,
        }
        write_json_output(payload, args.output, args.pretty)
        return 2

    assert extracted is not None
    write_json_output(build_result_payload(extracted, args), args.output, args.pretty)
    return 0


if __name__ == "__main__":
    sys.exit(main())
