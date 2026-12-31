#!/usr/bin/env python3
"""Verify chat-to-md Markdown archives (_full.md, _summary.md, INDEX.md).

Zero external dependencies (Python 3.9+ standard library only).
Agent-agnostic: checks turn numbering, duplicate anchors, internal anchor
links, relative file/image links, image thumbnail heights, and KaTeX
display math ($$ ... $$) indentation & blank-line rules.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote

# Ensure sibling scripts/ modules are importable regardless of cwd.
_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from markdown_utils import (  # noqa: E402
    LEGACY_DISPLAY_MATH_RE,
    LEGACY_INLINE_MATH_RE,
    split_code_fence_mask,
    strip_inline_code,
)

ANCHOR_RE = re.compile(r'<a\s+id="([^"]+)"\s*>\s*</a>')
MD_LINK_RE = re.compile(r"!?\[(?:[^\[\]]|\[[^\]]*\])*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
HTML_HREF_RE = re.compile(r'<a\s+[^>]*href="([^"]+)"')
HTML_IMG_RE = re.compile(r"<img\s+([^>]+)>")
ATTR_SRC_RE = re.compile(r'src="([^"]+)"')
ATTR_HEIGHT_RE = re.compile(r'height="(\d+)"')
TURN_META_RE = re.compile(
    r"(?:\*\*(?:Total\s+Turns|総ターン数):?\*\*:?|(?:Total\s+Turns|総ターン数):)\s*(\d+)",
    re.I,
)
UNESCAPED_DOLLAR_RE = re.compile(r"(?<!\\)\$")
TURN_ID_RE = re.compile(r"^turn-(\d+)$")


@dataclass
class CheckContext:
    md_path: Path
    errors: list[str]
    warnings: list[str]


def is_external_url(target: str) -> bool:
    return bool(re.match(r"^(https?://|mailto:|file://|data:|tel:)", target, re.I))


def check_path_exists(resolved: Path) -> str:
    """Return 'ok', 'missing', or 'unreadable' (e.g. blocked by sandbox)."""
    try:
        os.stat(resolved)
        return "ok"
    except PermissionError:
        return "unreadable"
    except OSError:
        return "missing"


def verify_relative_target(
    ctx: CheckContext,
    idx: int,
    target: str,
    path_part: str,
    kind: str,
) -> bool:
    """Check a resolved relative link target and record errors/warnings. Return True if ok."""
    status = check_path_exists((ctx.md_path.parent / path_part).resolve())
    if status == "missing":
        ctx.errors.append(f"{ctx.md_path.name}:{idx}: broken {kind} -> {target}")
        return False
    if status == "unreadable":
        ctx.warnings.append(
            f"{ctx.md_path.name}:{idx}: cannot verify {kind} "
            f"(permission denied / outside sandbox) -> {target}"
        )
        return False
    return True


def extract_local_target(raw: str) -> tuple[str, str] | None:
    """Return (target, path_part) for a local relative target, or None to skip."""
    target = raw.strip()
    if not target or is_external_url(target):
        return None
    path_part = unquote(target.split("#", 1)[0])
    if not path_part:
        return None
    return target, path_part


def classify_link_target(raw: str) -> tuple[str, str, str]:
    """Classify a link target as ('skip', '', ''), ('anchor', target, id), or ('relative', target, path)."""
    target = raw.strip()
    if not target or is_external_url(target):
        return "skip", "", ""
    if target.startswith("#"):
        return "anchor", target, target[1:]
    local = extract_local_target(target)
    if local is None:
        return "skip", "", ""
    return "relative", local[0], local[1]


def extract_local_img_target(attrs: str) -> tuple[str, str] | None:
    """Return (src, path_part) for a local relative <img> src, or None to skip."""
    src_m = ATTR_SRC_RE.search(attrs)
    if not src_m:
        return None
    return extract_local_target(src_m.group(1))


def check_line_links(
    ctx: CheckContext,
    idx: int,
    clean: str,
    internal_links: list[tuple[int, str]],
) -> int:
    checked = 0
    for pattern, kind in ((MD_LINK_RE, "relative link"), (HTML_HREF_RE, "HTML link")):
        for m in pattern.finditer(clean):
            category, target, value = classify_link_target(m.group(1))
            if category == "skip":
                continue
            if category == "anchor":
                internal_links.append((idx, value))
            else:
                checked += 1
                verify_relative_target(ctx, idx, target, value, kind)
    return checked


def check_line_images(
    ctx: CheckContext,
    idx: int,
    clean: str,
    in_details: bool,
    check_img_height: bool,
) -> int:
    checked = 0
    for m in HTML_IMG_RE.finditer(clean):
        attrs = m.group(1)
        local = extract_local_img_target(attrs)
        if local is None:
            continue
        src, path_part = local
        checked += 1
        if not verify_relative_target(ctx, idx, src, path_part, "image src"):
            continue
        if not check_img_height:
            continue
        h_m = ATTR_HEIGHT_RE.search(attrs)
        if h_m:
            h_val = int(h_m.group(1))
            limit = 100 if in_details else 200
            if h_val > limit:
                ctx.warnings.append(
                    f"{ctx.md_path.name}:{idx}: image height={h_val} exceeds {limit}px ({src})"
                )
    return checked


def check_relative_links(
    ctx: CheckContext,
    lines: list[str],
    fence_mask: list[bool],
    check_img_height: bool = False,
) -> tuple[int, list[tuple[int, str]]]:
    """Check relative file links and collect internal (#anchor) links."""
    checked = 0
    internal_links: list[tuple[int, str]] = []
    in_details = False

    for idx, line in enumerate(lines, 1):
        if fence_mask[idx - 1]:
            continue
        if "<details" in line:
            in_details = True
        elif "</details>" in line:
            in_details = False

        clean = strip_inline_code(line)
        checked += check_line_links(ctx, idx, clean, internal_links)
        checked += check_line_images(ctx, idx, clean, in_details, check_img_height)

    return checked, internal_links


def check_single_line_math(
    md_name: str, idx: int, lines: list[str], stripped: str, errors: list[str]
) -> None:
    if idx > 1 and lines[idx - 2].strip() != "":
        errors.append(f"{md_name}:{idx}: missing blank line before display math $$")
    if idx < len(lines) and lines[idx].strip() != "":
        errors.append(f"{md_name}:{idx}: missing blank line after display math $$")
    if UNESCAPED_DOLLAR_RE.search(stripped[2:-2]):
        errors.append(f"{md_name}:{idx}: unescaped '$' inside display math block")


def check_math_body_line(
    md_name: str,
    idx: int,
    line: str,
    open_indent: str,
    open_line: int,
    errors: list[str],
) -> None:
    cur_indent = line[: len(line) - len(line.lstrip(" "))]
    if len(cur_indent) < len(open_indent):
        errors.append(
            f"{md_name}:{idx}: math body indent ({len(cur_indent)}) is less than "
            f"opening $$ indent ({len(open_indent)}, line {open_line})"
        )
    if UNESCAPED_DOLLAR_RE.search(line):
        errors.append(
            f"{md_name}:{idx}: unescaped '$' inside display math block (started line {open_line})"
        )


def check_math_close(
    md_name: str,
    idx: int,
    lines: list[str],
    indent: str,
    open_state: tuple[int, str],
    errors: list[str],
) -> None:
    open_line, open_indent = open_state
    if indent != open_indent:
        errors.append(
            f"{md_name}:{idx}: closing $$ indent ({len(indent)} spaces) != "
            f"opening $$ indent ({len(open_indent)} spaces, line {open_line})"
        )
    if idx < len(lines) and lines[idx].strip() != "":
        errors.append(f"{md_name}:{idx}: missing blank line after display math $$")


def check_katex_blocks(
    md_path: Path,
    lines: list[str],
    fence_mask: list[bool],
    errors: list[str],
) -> int:
    """Validate $$ ... $$ display math blocks outside fenced code blocks."""
    md_name = md_path.name
    blocks = 0
    in_math = False
    open_line = 0
    open_indent = ""

    for idx, line in enumerate(lines, 1):
        if fence_mask[idx - 1]:
            continue
        stripped = line.strip()

        if not in_math and stripped.startswith("$$") and stripped.endswith("$$") and len(stripped) > 4:
            blocks += 1
            check_single_line_math(md_name, idx, lines, stripped, errors)
            continue

        if stripped == "$$":
            indent = line[: len(line) - len(line.lstrip(" "))]
            if not in_math:
                in_math, open_line, open_indent = True, idx, indent
                blocks += 1
                if idx > 1 and lines[idx - 2].strip() != "":
                    errors.append(f"{md_name}:{idx}: missing blank line before display math $$")
            else:
                check_math_close(md_name, idx, lines, indent, (open_line, open_indent), errors)
                in_math = False
        elif in_math and stripped != "":
            check_math_body_line(md_name, idx, line, open_indent, open_line, errors)

    if in_math:
        errors.append(f"{md_name}:{open_line}: unclosed display math $$ block")
    return blocks


def collect_anchors(
    md_name: str,
    lines: list[str],
    fence_mask: list[bool],
    errors: list[str],
) -> list[str]:
    anchors: list[str] = []
    anchor_lines: dict[str, list[int]] = {}
    for idx, line in enumerate(lines, 1):
        if fence_mask[idx - 1]:
            continue
        matches = list(ANCHOR_RE.finditer(strip_inline_code(line)))
        if not matches:
            continue
        if ANCHOR_RE.sub("", line).strip():
            errors.append(
                f"{md_name}:{idx}: anchor must be on its own line (found non-anchor content on same line)"
            )
        for m in matches:
            aid = m.group(1)
            anchors.append(aid)
            anchor_lines.setdefault(aid, []).append(idx)

    for aid, lnums in anchor_lines.items():
        if len(lnums) > 1:
            joined = ", ".join(str(n) for n in lnums)
            errors.append(f"{md_name}: duplicate anchor id='{aid}' on lines {joined}")
    return anchors


def check_turn_sequence(
    md_name: str,
    anchors: list[str],
    lines: list[str],
    errors: list[str],
) -> tuple[int, int | None]:
    turn_nums = [int(m.group(1)) for aid in anchors if (m := TURN_ID_RE.match(aid))]
    expected = list(range(1, len(turn_nums) + 1))
    if turn_nums != expected:
        errors.append(
            f"{md_name}: turn anchors not sequential 1..{len(turn_nums)} "
            f"(found {len(turn_nums)} anchors; first mismatch near {turn_nums[:10]})"
        )

    header_text = "\n".join(lines[:40])
    meta_m = TURN_META_RE.search(header_text)
    meta_turns = int(meta_m.group(1)) if meta_m else None
    if meta_turns is not None and meta_turns != len(turn_nums):
        errors.append(
            f"{md_name}: header turn count ({meta_turns}) != turn anchor count ({len(turn_nums)})"
        )
    return len(turn_nums), meta_turns


def check_anchor_links(
    md_name: str,
    anchors: list[str],
    internal_links: list[tuple[int, str]],
    errors: list[str],
) -> None:
    anchor_set = set(anchors)
    for lnum, target in internal_links:
        if target not in anchor_set:
            errors.append(f"{md_name}:{lnum}: broken internal anchor link -> #{target}")

    linked_targets = {target for _, target in internal_links}
    missing = [aid for aid in anchors if TURN_ID_RE.match(aid) and aid not in linked_targets]
    if missing:
        preview = ", ".join(missing[:10])
        suffix = f" (+{len(missing) - 10} more)" if len(missing) > 10 else ""
        errors.append(f"{md_name}: turn anchor(s) not linked in TOC -> {preview}{suffix}")


def check_legacy_math_delimiters(
    md_name: str,
    lines: list[str],
    fence_mask: list[bool],
    errors: list[str],
) -> None:
    """Detect unnormalized LaTeX \\(...\\) or \\[...\\] delimiters outside code and $$ blocks."""
    in_math = False
    for idx, line in enumerate(lines, 1):
        if fence_mask[idx - 1]:
            continue
        stripped = line.strip()
        if stripped == "$$":
            in_math = not in_math
            continue
        if in_math:
            continue
        clean = strip_inline_code(line)
        if LEGACY_INLINE_MATH_RE.search(clean):
            errors.append(
                f"{md_name}:{idx}: unnormalized LaTeX inline math '\\(...\\)' (convert to '$...$')"
            )
        if LEGACY_DISPLAY_MATH_RE.search(clean):
            errors.append(
                f"{md_name}:{idx}: unnormalized LaTeX display math '\\[...\\]' (convert to '$$...$$')"
            )


def verify_full(full_md: Path, errors: list[str], warnings: list[str]) -> dict[str, Any]:
    lines = full_md.read_text(encoding="utf-8").splitlines()
    fence_mask = split_code_fence_mask(lines)
    ctx = CheckContext(md_path=full_md, errors=errors, warnings=warnings)

    anchors = collect_anchors(full_md.name, lines, fence_mask, errors)
    turn_count, meta_turns = check_turn_sequence(full_md.name, anchors, lines, errors)
    rel_count, internal_links = check_relative_links(ctx, lines, fence_mask, check_img_height=True)
    check_anchor_links(full_md.name, anchors, internal_links, errors)
    math_blocks = check_katex_blocks(full_md, lines, fence_mask, errors)
    check_legacy_math_delimiters(full_md.name, lines, fence_mask, errors)

    return {
        "file": str(full_md),
        "anchors": len(anchors),
        "turns": turn_count,
        "header_turns": meta_turns,
        "internal_links": len(internal_links),
        "relative_links": rel_count,
        "math_blocks": math_blocks,
    }


def verify_aux(md_path: Path, errors: list[str], warnings: list[str]) -> dict[str, Any]:
    lines = md_path.read_text(encoding="utf-8").splitlines()
    fence_mask = split_code_fence_mask(lines)
    ctx = CheckContext(md_path=md_path, errors=errors, warnings=warnings)
    rel_count, _ = check_relative_links(ctx, lines, fence_mask)
    math_blocks = check_katex_blocks(md_path, lines, fence_mask, errors)
    check_legacy_math_delimiters(md_path.name, lines, fence_mask, errors)
    return {
        "file": str(md_path),
        "relative_links": rel_count,
        "math_blocks": math_blocks,
    }


def verify_optional_target(
    label: str,
    explicit_path: Path | None,
    fallback_path: Path | None,
    errors: list[str],
    warnings: list[str],
) -> dict[str, Any] | None:
    target = explicit_path
    if target is None and fallback_path is not None and fallback_path.is_file():
        target = fallback_path
    if target is None:
        return None
    resolved = target.expanduser().resolve()
    if resolved.is_file():
        return verify_aux(resolved, errors, warnings)
    errors.append(f"{label} file not found: {resolved}")
    return None


def print_text_report(
    full_md: Path,
    stats: dict[str, Any],
    warnings: list[str],
    errors: list[str],
) -> None:
    fstat = stats["full"]
    print(
        f"Verified {full_md.name}: turns={fstat['turns']}, anchors={fstat['anchors']}, "
        f"internal_links={fstat['internal_links']}, rel_links={fstat['relative_links']}, "
        f"math_blocks={fstat['math_blocks']}"
    )
    for key in ("summary", "index"):
        if key in stats:
            name = Path(stats[key]["file"]).name
            print(f"Verified {name}: rel_links={stats[key]['relative_links']}")
    if warnings:
        print(f"Warnings ({len(warnings)}):")
        for w in warnings:
            print(f"  [WARN] {w}")
    if errors:
        print(f"Errors ({len(errors)}):")
        for e in errors:
            print(f"  [ERR]  {e}")
    else:
        print("OK: 0 errors.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Verify chat-to-md Markdown archives (_full.md, _summary.md, INDEX.md)."
    )
    parser.add_argument("full_md", type=Path, help="Path to <chat-name>_full.md")
    parser.add_argument("--summary", type=Path, default=None, help="Path to <chat-name>_summary.md")
    parser.add_argument("--index", type=Path, default=None, help="Path to INDEX.md")
    parser.add_argument("--no-index", action="store_true", help="Skip INDEX.md verification")
    parser.add_argument("--json", action="store_true", help="Output JSON report")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    full_md = args.full_md.expanduser().resolve()
    if not full_md.is_file():
        print(f"Error: file not found: {full_md}", file=sys.stderr)
        return 1

    errors: list[str] = []
    warnings: list[str] = []
    stats: dict[str, Any] = {"full": verify_full(full_md, errors, warnings)}

    summary_fallback = (
        full_md.with_name(full_md.name[: -len("_full.md")] + "_summary.md")
        if full_md.name.endswith("_full.md")
        else None
    )
    summary_stat = verify_optional_target("summary", args.summary, summary_fallback, errors, warnings)
    if summary_stat is not None:
        stats["summary"] = summary_stat

    if not args.no_index:
        index_stat = verify_optional_target(
            "index", args.index, full_md.parent / "INDEX.md", errors, warnings
        )
        if index_stat is not None:
            stats["index"] = index_stat

    report = {"ok": not errors, "errors": errors, "warnings": warnings, "stats": stats}
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print_text_report(full_md, stats, warnings, errors)
    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main())
