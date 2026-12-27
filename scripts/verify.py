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
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import unquote

FENCE_RE = re.compile(r"^(\s*)(`{3,}|~{3,})")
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


def strip_inline_code(line: str) -> str:
    return re.sub(r"`[^`]*`", "", line)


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


def split_code_fence_mask(lines: List[str]) -> List[bool]:
    """Return a boolean mask: True if line is inside a fenced code block."""
    in_fence = False
    fence_char = ""
    fence_len = 0
    mask: List[bool] = []
    for line in lines:
        m = FENCE_RE.match(line)
        if not in_fence:
            if m:
                in_fence = True
                fence_char = m.group(2)[0]
                fence_len = len(m.group(2))
                mask.append(True)
            else:
                mask.append(False)
        else:
            mask.append(True)
            if m and m.group(2)[0] == fence_char and len(m.group(2)) >= fence_len:
                rest = line[m.end() :].strip()
                if not rest:
                    in_fence = False
    return mask


def verify_relative_target(
    md_path: Path,
    idx: int,
    target: str,
    path_part: str,
    kind: str,
    errors: List[str],
    warnings: List[str],
) -> bool:
    """Check a resolved relative link target and record errors/warnings. Return True if ok."""
    status = check_path_exists((md_path.parent / path_part).resolve())
    if status == "missing":
        errors.append("%s:%d: broken %s -> %s" % (md_path.name, idx, kind, target))
        return False
    if status == "unreadable":
        warnings.append(
            "%s:%d: cannot verify %s (permission denied / outside sandbox) -> %s"
            % (md_path.name, idx, kind, target)
        )
        return False
    return True


def extract_local_target(raw: str) -> Optional[Tuple[str, str]]:
    """Return (target, path_part) for a local relative target, or None to skip."""
    target = raw.strip()
    if not target or is_external_url(target):
        return None
    path_part = unquote(target.split("#", 1)[0])
    if not path_part:
        return None
    return target, path_part


def classify_link_target(raw: str) -> Tuple[str, str, str]:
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


def extract_local_img_target(attrs: str) -> Optional[Tuple[str, str]]:
    """Return (src, path_part) for a local relative <img> src, or None to skip."""
    src_m = ATTR_SRC_RE.search(attrs)
    if not src_m:
        return None
    return extract_local_target(src_m.group(1))


def check_relative_links(
    md_path: Path,
    lines: List[str],
    fence_mask: List[bool],
    errors: List[str],
    warnings: List[str],
    check_img_height: bool = False,
) -> Tuple[int, List[Tuple[int, str]]]:
    """Check relative file links and collect internal (#anchor) links."""
    checked = 0
    internal_links: List[Tuple[int, str]] = []
    in_details = False

    for idx, (line, is_code) in enumerate(zip(lines, fence_mask), 1):
        if is_code:
            continue
        if "<details" in line:
            in_details = True
        elif "</details>" in line:
            in_details = False

        clean = strip_inline_code(line)

        # Markdown links and HTML <a href="...">
        for pattern, kind in ((MD_LINK_RE, "relative link"), (HTML_HREF_RE, "HTML link")):
            for m in pattern.finditer(clean):
                category, target, value = classify_link_target(m.group(1))
                if category == "skip":
                    continue
                if category == "anchor":
                    internal_links.append((idx, value))
                else:
                    checked += 1
                    verify_relative_target(md_path, idx, target, value, kind, errors, warnings)

        # HTML <img ...>
        for m in HTML_IMG_RE.finditer(clean):
            attrs = m.group(1)
            local = extract_local_img_target(attrs)
            if local is None:
                continue
            src, path_part = local
            checked += 1
            if not verify_relative_target(
                md_path, idx, src, path_part, "image src", errors, warnings
            ):
                continue

            if check_img_height:
                h_m = ATTR_HEIGHT_RE.search(attrs)
                if h_m:
                    h_val = int(h_m.group(1))
                    limit = 100 if in_details else 200
                    if h_val > limit:
                        warnings.append(
                            "%s:%d: image height=%d exceeds %dpx (%s)"
                            % (md_path.name, idx, h_val, limit, src)
                        )

    return checked, internal_links


def check_katex_blocks(
    md_path: Path,
    lines: List[str],
    fence_mask: List[bool],
    errors: List[str],
) -> int:
    """Validate $$ ... $$ display math blocks outside fenced code blocks."""
    blocks = 0
    in_math = False
    open_line = 0
    open_indent = ""

    for idx, (line, is_code) in enumerate(zip(lines, fence_mask), 1):
        if is_code:
            continue
        stripped = line.strip()

        # Single-line $$ ... $$
        if not in_math and stripped.startswith("$$") and stripped.endswith("$$") and len(stripped) > 4:
            blocks += 1
            if idx > 1 and lines[idx - 2].strip() != "":
                errors.append("%s:%d: missing blank line before display math $$" % (md_path.name, idx))
            if idx < len(lines) and lines[idx].strip() != "":
                errors.append("%s:%d: missing blank line after display math $$" % (md_path.name, idx))
            inner = stripped[2:-2]
            if UNESCAPED_DOLLAR_RE.search(inner):
                errors.append("%s:%d: unescaped '$' inside display math block" % (md_path.name, idx))
            continue

        if stripped == "$$":
            indent = line[: len(line) - len(line.lstrip(" "))]
            if not in_math:
                in_math = True
                open_line = idx
                open_indent = indent
                blocks += 1
                if idx > 1 and lines[idx - 2].strip() != "":
                    errors.append(
                        "%s:%d: missing blank line before display math $$" % (md_path.name, idx)
                    )
            else:
                if indent != open_indent:
                    errors.append(
                        "%s:%d: closing $$ indent (%d spaces) != opening $$ indent (%d spaces, line %d)"
                        % (md_path.name, idx, len(indent), len(open_indent), open_line)
                    )
                if idx < len(lines) and lines[idx].strip() != "":
                    errors.append(
                        "%s:%d: missing blank line after display math $$" % (md_path.name, idx)
                    )
                in_math = False
        elif in_math:
            if stripped != "":
                cur_indent = line[: len(line) - len(line.lstrip(" "))]
                if len(cur_indent) < len(open_indent):
                    errors.append(
                        "%s:%d: math body indent (%d) is less than opening $$ indent (%d, line %d)"
                        % (md_path.name, idx, len(cur_indent), len(open_indent), open_line)
                    )
                if UNESCAPED_DOLLAR_RE.search(line):
                    errors.append(
                        "%s:%d: unescaped '$' inside display math block (started line %d)"
                        % (md_path.name, idx, open_line)
                    )

    if in_math:
        errors.append("%s:%d: unclosed display math $$ block" % (md_path.name, open_line))

    return blocks


def verify_full(full_md: Path, errors: List[str], warnings: List[str]) -> Dict[str, Any]:
    lines = full_md.read_text(encoding="utf-8").splitlines()
    fence_mask = split_code_fence_mask(lines)

    # Collect anchors
    anchors: List[str] = []
    anchor_lines: Dict[str, List[int]] = {}
    for idx, (line, is_code) in enumerate(zip(lines, fence_mask), 1):
        if is_code:
            continue
        for m in ANCHOR_RE.finditer(strip_inline_code(line)):
            aid = m.group(1)
            anchors.append(aid)
            anchor_lines.setdefault(aid, []).append(idx)

    for aid, lnums in anchor_lines.items():
        if len(lnums) > 1:
            errors.append(
                "%s: duplicate anchor id='%s' on lines %s"
                % (full_md.name, aid, ", ".join(str(n) for n in lnums))
            )

    # Turn numbering check
    turn_nums: List[int] = []
    for aid in anchors:
        tm = re.match(r"^turn-(\d+)$", aid)
        if tm:
            turn_nums.append(int(tm.group(1)))

    expected = list(range(1, len(turn_nums) + 1))
    if turn_nums != expected:
        errors.append(
            "%s: turn anchors not sequential 1..%d (found %d anchors; first mismatch near %s)"
            % (full_md.name, len(turn_nums), len(turn_nums), turn_nums[:10])
        )

    # Compare against header metadata Total Turns / 総ターン数
    header_text = "\n".join(lines[:40])
    meta_m = TURN_META_RE.search(header_text)
    meta_turns: Optional[int] = int(meta_m.group(1)) if meta_m else None
    if meta_turns is not None and meta_turns != len(turn_nums):
        errors.append(
            "%s: header turn count (%d) != turn anchor count (%d)"
            % (full_md.name, meta_turns, len(turn_nums))
        )

    rel_count, internal_links = check_relative_links(
        full_md, lines, fence_mask, errors, warnings, check_img_height=True
    )

    anchor_set: Set[str] = set(anchors)
    for lnum, target in internal_links:
        if target not in anchor_set:
            errors.append("%s:%d: broken internal anchor link -> #%s" % (full_md.name, lnum, target))

    linked_targets: Set[str] = {target for _, target in internal_links}
    missing_toc_turns = [
        aid for aid in anchors if re.match(r"^turn-\d+$", aid) and aid not in linked_targets
    ]
    if missing_toc_turns:
        preview = ", ".join(missing_toc_turns[:10])
        suffix = (
            " (+%d more)" % (len(missing_toc_turns) - 10)
            if len(missing_toc_turns) > 10
            else ""
        )
        errors.append(
            "%s: turn anchor(s) not linked in TOC -> %s%s" % (full_md.name, preview, suffix)
        )

    math_blocks = check_katex_blocks(full_md, lines, fence_mask, errors)

    return {
        "file": str(full_md),
        "anchors": len(anchors),
        "turns": len(turn_nums),
        "header_turns": meta_turns,
        "internal_links": len(internal_links),
        "relative_links": rel_count,
        "math_blocks": math_blocks,
    }


def verify_aux(md_path: Path, errors: List[str], warnings: List[str]) -> Dict[str, Any]:
    lines = md_path.read_text(encoding="utf-8").splitlines()
    fence_mask = split_code_fence_mask(lines)
    rel_count, _ = check_relative_links(md_path, lines, fence_mask, errors, warnings)
    math_blocks = check_katex_blocks(md_path, lines, fence_mask, errors)
    return {
        "file": str(md_path),
        "relative_links": rel_count,
        "math_blocks": math_blocks,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify chat-to-md Markdown archives (_full.md, _summary.md, INDEX.md)."
    )
    parser.add_argument("full_md", type=Path, help="Path to <chat-name>_full.md")
    parser.add_argument("--summary", type=Path, default=None, help="Path to <chat-name>_summary.md")
    parser.add_argument("--index", type=Path, default=None, help="Path to INDEX.md")
    parser.add_argument("--no-index", action="store_true", help="Skip INDEX.md verification")
    parser.add_argument("--json", action="store_true", help="Output JSON report")
    args = parser.parse_args(argv)

    full_md = args.full_md.expanduser().resolve()
    if not full_md.is_file():
        print("Error: file not found: %s" % full_md, file=sys.stderr)
        return 1

    errors: List[str] = []
    warnings: List[str] = []
    stats: Dict[str, Any] = {}

    stats["full"] = verify_full(full_md, errors, warnings)

    # Auto-detect sibling _summary.md
    summary_md = args.summary
    if summary_md is None and full_md.name.endswith("_full.md"):
        cand = full_md.with_name(full_md.name[: -len("_full.md")] + "_summary.md")
        if cand.is_file():
            summary_md = cand
    if summary_md is not None:
        summary_md = summary_md.expanduser().resolve()
        if summary_md.is_file():
            stats["summary"] = verify_aux(summary_md, errors, warnings)
        else:
            errors.append("summary file not found: %s" % summary_md)

    # Auto-detect INDEX.md in same directory
    if not args.no_index:
        index_md = args.index
        if index_md is None:
            cand = full_md.parent / "INDEX.md"
            if cand.is_file():
                index_md = cand
        if index_md is not None:
            index_md = index_md.expanduser().resolve()
            if index_md.is_file():
                stats["index"] = verify_aux(index_md, errors, warnings)
            else:
                errors.append("index file not found: %s" % index_md)

    report = {
        "ok": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "stats": stats,
    }

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        fstat = stats["full"]
        print(
            "Verified %s: turns=%d, anchors=%d, internal_links=%d, rel_links=%d, math_blocks=%d"
            % (
                full_md.name,
                fstat["turns"],
                fstat["anchors"],
                fstat["internal_links"],
                fstat["relative_links"],
                fstat["math_blocks"],
            )
        )
        if "summary" in stats:
            print("Verified %s: rel_links=%d" % (Path(stats["summary"]["file"]).name, stats["summary"]["relative_links"]))
        if "index" in stats:
            print("Verified %s: rel_links=%d" % (Path(stats["index"]["file"]).name, stats["index"]["relative_links"]))
        if warnings:
            print("Warnings (%d):" % len(warnings))
            for w in warnings:
                print("  [WARN] %s" % w)
        if errors:
            print("Errors (%d):" % len(errors))
            for e in errors:
                print("  [ERR]  %s" % e)
        else:
            print("OK: 0 errors.")

    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main())
