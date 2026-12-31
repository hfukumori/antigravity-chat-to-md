"""Shared Markdown/LaTeX utilities for chat-to-md scripts (extract.py & verify.py)."""

from __future__ import annotations

import re

FENCE_RE = re.compile(r"^(\s*)(`{3,}|~{3,})")
INLINE_CODE_RE = re.compile(r"(`+)(?!`).*?(?<!`)\1(?!`)")
INLINE_CODE_SPLIT_RE = re.compile(r"((`+)(?!`).*?(?<!`)\2(?!`))")

LATEX_INLINE_RE = re.compile(r"(?<!\\)\\\((.+?)(?<!\\)\\\)")
LATEX_DISPLAY_LINE_RE = re.compile(r"^(\s*)\\\[(.+?)\\\]\s*$")
LEGACY_INLINE_MATH_RE = re.compile(r"(?<!\\)\\\(.+?(?<!\\)\\\)")
LEGACY_DISPLAY_MATH_RE = re.compile(r"(?<!\\)\\\[(?:\s*$|.+?(?<!\\)\\\])")


def strip_inline_code(line: str) -> str:
    """Remove inline backtick code spans from a Markdown line."""
    return INLINE_CODE_RE.sub("", line)


def update_fence_state(
    line: str,
    in_fence: bool,
    fence_char: str,
    fence_len: int,
) -> tuple[bool, str, int]:
    """Advance fenced code block state by one line."""
    m = FENCE_RE.match(line)
    if not in_fence:
        if m:
            return True, m.group(2)[0], len(m.group(2))
        return False, "", 0
    if (
        m
        and m.group(2)[0] == fence_char
        and len(m.group(2)) >= fence_len
        and not line[m.end() :].strip()
    ):
        return False, "", 0
    return True, fence_char, fence_len


def split_code_fence_mask(lines: list[str]) -> list[bool]:
    """Return a boolean mask: True if line is inside (or delimits) a fenced code block."""
    in_fence, fence_char, fence_len = False, "", 0
    mask: list[bool] = []
    for line in lines:
        was_in = in_fence
        in_fence, fence_char, fence_len = update_fence_state(
            line, in_fence, fence_char, fence_len
        )
        mask.append(was_in or in_fence)
    return mask


def _replace_inline_latex(segment: str) -> str:
    def repl(m: re.Match[str]) -> str:
        inner = m.group(1).strip()
        return f"${inner}$" if inner else m.group(0)

    return LATEX_INLINE_RE.sub(repl, segment)


def normalize_inline_latex_line(line: str) -> str:
    """Convert \\(...\\) to $...$ outside inline code spans."""
    if r"\(" not in line:
        return line
    parts = INLINE_CODE_SPLIT_RE.split(line)
    rebuilt: list[str] = []
    for idx in range(0, len(parts), 3):
        rebuilt.append(_replace_inline_latex(parts[idx]))
        if idx + 1 < len(parts):
            rebuilt.append(parts[idx + 1])
    return "".join(rebuilt)


def _append_blank_if_needed(out: list[str]) -> None:
    if out and out[-1].strip() != "":
        out.append("")


def _handle_display_body(
    line: str,
    stripped: str,
    display_indent: str,
    has_next_nonempty: bool,
    out: list[str],
) -> bool:
    """Process a line inside a \\[ ... \\] block. Return False when block closes."""
    if stripped == r"\]":
        out.append(f"{display_indent}$$")
        if has_next_nonempty:
            out.append("")
        return False
    if stripped == "":
        out.append("")
        return True
    cur_indent = line[: len(line) - len(line.lstrip(" "))]
    out.append(line if len(cur_indent) >= len(display_indent) else f"{display_indent}{stripped}")
    return True


def normalize_latex_delimiters(text: str) -> str:
    """Normalize \\(...\\) -> $...$ and \\[...\\] -> $$...$$ outside fenced/inline code."""
    if not text or (r"\(" not in text and r"\[" not in text):
        return text

    lines = text.splitlines()
    out: list[str] = []
    in_fence, fence_char, fence_len = False, "", 0
    in_display = False
    display_indent = ""

    for i, line in enumerate(lines):
        was_in_fence = in_fence
        in_fence, fence_char, fence_len = update_fence_state(
            line, in_fence, fence_char, fence_len
        )
        if was_in_fence or in_fence:
            out.append(line)
            continue

        stripped = line.strip()
        has_next_nonempty = i + 1 < len(lines) and lines[i + 1].strip() != ""
        if not in_display and stripped == r"\[":
            display_indent = line[: len(line) - len(line.lstrip(" "))]
            _append_blank_if_needed(out)
            out.append(f"{display_indent}$$")
            in_display = True
            continue
        if in_display:
            in_display = _handle_display_body(
                line, stripped, display_indent, has_next_nonempty, out
            )
            continue

        single_m = LATEX_DISPLAY_LINE_RE.match(line)
        if single_m:
            ind, inner = single_m.group(1), single_m.group(2).strip()
            _append_blank_if_needed(out)
            out.extend([f"{ind}$$", f"{ind}{inner}", f"{ind}$$"])
            if has_next_nonempty:
                out.append("")
            continue

        out.append(normalize_inline_latex_line(line))

    return "\n".join(out)
