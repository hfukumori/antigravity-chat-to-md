---
name: chat-to-md
description: >-
  Convert and incrementally update Antigravity, OpenCode, Codex, or Claude Code
  conversation transcripts (or externally exported Markdown chat log files) into
  structured, readable Markdown archives: a full log (_full.md) with table of
  contents, anchors, image thumbnails, and normalized KaTeX math, plus a
  structured summary (_summary.md). Use when the user asks to export, archive,
  or convert a chat, session, or Markdown chat log to full/summary archive
  format, or to create/update _full.md and _summary.md.
---

# Chat Log to Markdown

Convert and incrementally update local Antigravity, OpenCode, Codex, or Claude Code conversation transcripts into portable, easy-to-browse Markdown archives.

## Language Convention
- Match the language of section headings, collapsible labels, summaries, and optional file suffixes to the language of the source conversation (or the user's request).
  - Example (English): `## Table of Contents`, `User Prompts (N)`, `## Code Index`, `<chat-name>_troubleshooting.md`
  - Example (Japanese): `## 目次`, `ユーザー質問一覧（N件）`, `## 提示コード一覧`, `<chat-name>_トラブルシュート.md`

## 1. Output Location & File Naming
- **Default base folder:** `chats/` at the workspace (Git repository) root (e.g., `./chats/`). If the user specifies a different path (or workspace instructions define a different location), use that instead.
- **Per-chat naming convention:**
  - Full transcript log: `<chat-name>_full.md`
  - Structured summary: `<chat-name>_summary.md`
  - Images & attachments: `<chat-name>_files/` (kept adjacent for portability)
  - *(Optional, only when explicitly requested)* Troubleshooting guide: `<chat-name>_troubleshooting.md` (grouped by tool/domain, with turn links, symptoms, root causes, and resolutions)
  - **Filename characters:** Do not include spaces in `<chat-name>`—replace spaces with underscores (`_`) so Markdown links remain portable without URL encoding. When updating an existing archive, keep its existing filename.

## 2. Input Source & Extraction
- **Recommended (when Python 3.9+ is available):** Use the zero-dependency helper script bundled alongside this `SKILL.md` (`<skill-dir>/scripts/extract.py`, standard library only) for deterministic parsing, exclusion filtering, incremental turn detection, and attachment copying.
  - Typical `<skill-dir>` paths:
    - Antigravity: `~/.gemini/config/skills/chat-to-md`
    - OpenCode: `~/.config/opencode/skills/chat-to-md`
    - Codex: `~/.codex/skills/chat-to-md` (or `~/.agents/skills/chat-to-md`)
    - Claude Code: `~/.claude/skills/chat-to-md`
  ```bash
  # Extract turns to a temporary JSON file (use `py -3` or `python` on Windows)
  # `--source` defaults to `auto` (detects Antigravity, OpenCode, Codex, or Claude Code automatically)
  python3 <skill-dir>/scripts/extract.py \
    --conversation <conversation-or-session-id> \
    --out-dir ./chats \
    -o /tmp/chat-to-md-extract.json --pretty

  # Search by session title substring (OpenCode / Codex / Claude Code; exits with code 2 and `candidates` if multiple match)
  python3 <skill-dir>/scripts/extract.py \
    --source opencode --title "<partial-title>" \
    --out-dir ./chats \
    -o /tmp/chat-to-md-extract.json --pretty

  python3 <skill-dir>/scripts/extract.py \
    --source codex --title "<partial-title>" \
    --out-dir ./chats \
    -o /tmp/chat-to-md-extract.json --pretty

  python3 <skill-dir>/scripts/extract.py \
    --source claude --title "<partial-title>" \
    --out-dir ./chats \
    -o /tmp/chat-to-md-extract.json --pretty

  # List available local conversations
  python3 <skill-dir>/scripts/extract.py --source antigravity --list --pretty
  python3 <skill-dir>/scripts/extract.py --source opencode --list --pretty
  python3 <skill-dir>/scripts/extract.py --source codex --list --pretty
  python3 <skill-dir>/scripts/extract.py --source claude --list --pretty
  ```
  - Always inspect the `excluded` array in the output JSON; use `--exclude-turn <raw_turn>` for additional context-dependent meta turns or `--include-turn <raw_turn>` to override a false positive.
  - **Commentary filtering (all sources):** By default, extraction keeps only final assistant answers (omitting intermediate tool-step progress/commentary messages across Antigravity, OpenCode, Codex, and Claude Code). Pass `--include-commentary` if the user explicitly wants intermediate progress/commentary messages included.
  - **OpenCode database safety:** OpenCode's SQLite database (`$OPENCODE_DATA_DIR/opencode.db` or `~/.local/share/opencode/opencode.db`) is always accessed **read-only** (`mode=ro`, with automatic temp-copy fallback if WAL-locked). Never modify `opencode.db`.
- **Fallback (if Python is unavailable):**
  - **Antigravity:** Read `~/.gemini/antigravity/brain/<conversation-id>/.system_generated/logs/transcript.jsonl` directly. For lines containing `truncated_fields`, read only the corresponding line from `transcript_full.jsonl`.
  - **OpenCode:** Run `opencode session export <ses_...>` and parse its JSON (`user` messages and `assistant` `text` parts only; omit `reasoning`, `tool`, and control events).
  - **Codex:** Read `$CODEX_HOME/sessions/YYYY/MM/DD/rollout-<timestamp>-<session-id>.jsonl` (default `~/.codex/sessions/...`) directly; keep `response_item` `message` records (`role: "user"` excluding injected `<environment_context>` blocks, and `role: "assistant"` with `phase != "commentary"` unless commentary is requested).
  - **Claude Code:** Read `$CLAUDE_CONFIG_DIR/projects/<encoded-cwd>/<session-id>.jsonl` (default `~/.claude/projects/...`) directly; keep non-sidechain, non-meta `user` records (excluding `tool_result`-only messages) and `assistant` `text` blocks (omitting `thinking`, `tool_use`, and `stop_reason: "tool_use"` commentary steps unless requested).
- **External Markdown chat log input:** If the user supplies an externally exported Markdown chat log file, skip `scripts/extract.py` and parse its chronological User/Assistant turns directly. Preserve the original wording and code verbatim, and apply the same archive structure (Header Metadata—using the source filename/info instead of `Conversation ID` when unavailable—phase-based Table of Contents with collapsible prompt lists, Code Index when applicable, `#phase-...` / `#turn-NNN` anchors, KaTeX normalization, `INDEX.md` update, and `scripts/verify.py` verification).
- Do not dump raw tool-call logs, internal reasoning traces, or internal system messages. Organize User and Assistant exchanges chronologically (`Turn 1` through `Turn N`), preserving headings, lists, code blocks, tables, blockquotes, and math formatting.
- **Excluded turns** (omit both the user prompt and its assistant response; do not copy their attachments or consume turn numbers—number only archived turns sequentially from `Turn 1`):
  1. **Archive/export requests:** prompts asking to run this skill (e.g., exporting/archiving the chat or updating `_full.md` / `_summary.md`) and their responses.
  2. **Exclusion-tagged prompts:** user prompts starting with tags such as `[nolog]`, `[meta]`, `[noarchive]`, `[skip]`, `[ignore]`, `[offrecord]`, or `[private]` (case-insensitive; `-` and `_` interchangeable). Do not exclude unrecognized tags.
  3. **Meta turns:** prompts discussing archiving or logging rules themselves (e.g., "exclude this turn from the log").

## 3. Full Log (`_full.md`) Structure
1. **Header Metadata:** `Conversation ID` (UUID or `ses_...`), **Agent / Model** (`conversation.agent` and `conversation.models`, e.g., Antigravity (`model-a`), or comma-separated Codex (`model-a`, `model-b`) in order of appearance when switched mid-chat; omit if unavailable), time span (start–end timestamps), total turn count, last updated date, and a relative link to `<chat-name>_summary.md`.
2. **Table of Contents (`## Table of Contents` / localized equivalent):**
   - List phase/section titles (e.g., `Phase 1`, `Phase 2`) as links to `#phase-...`.
   - Directly below each phase heading, place a collapsible `<details>` block containing only that phase's user prompts (e.g., `<summary>User Prompts (N)</summary>`).
   - Link each prompt entry to `#turn-NNN` within the same file.
   - For turns with images, place clickable thumbnails (**max height `100px`**, linking to the original image) side-by-side directly below the prompt link.
3. **Code Index (`## Code Index` / localized equivalent — only when applicable):**
   - Include at the same `##` level as the Table of Contents **only** when the conversation contains implementation code (omit if it only contains ASCII diagrams, directory trees, or state diagrams).
   - Place a collapsible `<details>` block containing a **3-column** quick-reference table of the latest code (do not add a "Notes/Remarks" column). When code is rewritten or repeated across turns, list **only the latest version**, linking to `#code-tXXX-YY`.
   - Do not duplicate full code bodies inside collapsible blocks.
4. **Body:**
   - Insert `<a id="phase-..."></a>` and a `## Phase ...` heading immediately before the first turn of each phase.
   - Insert `<a id="turn-NNN"></a>` immediately before each turn, and `<a id="code-tXXX-YY"></a>` immediately before each code block referenced in the Code Index.
   - **Always place every `<a id="..."></a>` anchor on its own standalone line**—never inline it on the same line as a heading or a fenced code block opening (e.g., never write `<a id="code-t001-01"></a>```python`; put a newline between `</a>` and ```` ``` ````).
   - **Preserve original body text and code verbatim**—do not rewrite, paraphrase, or modernize content (only add anchors, phase headings, image thumbnails, local `file://` link normalization, and math normalization).

## 4. Images & Attachments
- Copy attached, generated, or referenced images and files (including inline Base64 images in OpenCode/Codex/Claude Code or database BLOB attachments in OpenCode) into `<chat-name>_files/`, prefixing filenames with the zero-padded turn number and sequence index (e.g., `turn_033_01_IMG_0421.png`).
- If an attachment entry has `"missing": true`, do not emit a broken link; add a brief note in the turn body indicating the original file was unavailable.
- **Image display height:** Combine `height` (fallback for GitHub, which strips inline `style`) with `style="height:auto; max-height:..."` (prevents upscaling small images in Antigravity IDE, VS Code, and Obsidian):
  - **In body:** `height="200" style="height:auto; max-height:200px;"`
  - **In Table of Contents (prompt list):** `height="100" style="height:auto; max-height:100px;"`
- Render clickable HTML thumbnails side-by-side linking to the full-size image:
  ```html
  <a href="./<chat-name>_files/<filename>.png"><img src="./<chat-name>_files/<filename>.png" alt="<original-filename>" height="200" style="height:auto; max-height:200px;"></a>
  ```
- Place non-image attachments (PDF, HTML, documents, etc.) in `<chat-name>_files/` and link to them with standard relative Markdown links.
- **Local `file://` citation links:**
  - When a local reference includes a line or line-range fragment (`#L123` / `#L123-L456`), include it in the visible label using `filename:L...` notation (e.g., `nanoGPT学習_full.md:L5292-L5296`).
  - If the target file is in the same archive directory (e.g., another file in `chats/`), convert the URL to a relative link: `[nanoGPT学習_full.md:L5292-L5296](./nanoGPT学習_full.md#L5292-L5296)` (or `[notes.md](./notes.md)` without line numbers).
  - For targets outside the archive directory, keep the original `file://` path intact (updating only the visible label when line numbers are present).

## 5. Math (LaTeX / KaTeX) Normalization
- **Normalize LaTeX delimiters (`\(...\)` / `\[...\]`):** Outside fenced code blocks and inline code spans, convert `\(...\)` to `$...$` (trimming leading/trailing whitespace inside the delimiters, e.g. `\( e^x \)` → `$e^x$`, for GitHub/Obsidian compatibility) and `\[...\]` to `$$ ... $$`. `scripts/extract.py` performs this automatically; apply it manually when importing external Markdown logs (such as ChatGPT exports) or running without Python.
- **Always validate display math blocks (`$$ ... $$`):** align the indentation of the opening `$$`, math body, and closing `$$`, and ensure blank lines immediately before and after the block (prevents `KaTeX parse error: Can't use function '$' in math mode`, especially inside lists).

## 6. Summary (`_summary.md`) Structure
- Metadata (`Conversation ID`, `Agent / Model` when available, total turn count, last updated date, relative link to `_full.md`).
- Project/discussion overview, phase-by-phase timeline (with turn numbers), key concepts & pitfalls/lessons learned, and open issues / next steps.
- Add cross-links to related chats or important files in `<chat-name>_files/` when relevant.

## 7. Index File (`INDEX.md`)
- Automatically create or update `INDEX.md` inside the output directory (e.g., `chats/INDEX.md`) after saving or updating an archive (unless the user asks to skip it):
  - **If `INDEX.md` does not exist:** Create it in the output directory with a clean Markdown table (Topic, Links, Tags, Summary) and a "Last Updated" date in the conversation's language.
  - **New chat:** Append a row (topic name, relative links to `summary` / `full`, tags, and a one-line summary) to the most appropriate existing section/table, and update the top-level "Last Updated" date if present.
  - **Existing chat update:** Preserve the user's manual section layout and categorization; only update links (e.g., newly added `_summary.md` or troubleshooting file), the one-line summary, and the "Last Updated" date.

## 8. Verification Checklist
Before finishing, run the bundled verification script (when Python 3.9+ is available) and fix all errors until it exits with `0`:
```bash
python3 <skill-dir>/scripts/verify.py ./chats/<chat-name>_full.md
```
If Python is unavailable, verify all of the following manually:
- Zero missing or duplicated turns/messages.
- Zero broken relative links to images, attachments, or from `INDEX.md`.
- Zero broken internal anchors (`#phase-...`, `#turn-...`, `#code-...`), and every `turn-NNN` anchor in the body is linked from the Table of Contents.
- Consistent indentation and surrounding blank lines on every `$$` display math block, and no unnormalized `\(...\)` or `\[...\]` math delimiters outside code blocks.

## 9. Incremental Update Rules
When target files already exist, **preserve all existing body text and manual user edits**; extract and append only the turns added after the last archived turn. For every incremental update, make sure **all** of the following are updated—do not just append raw text to the bottom:
- **Open last turn (`archive.last_turn_open: true`):** If the previously archived last turn had no Assistant section yet, `scripts/extract.py` automatically re-extracts from `existing_last_turn - 1`. Do not duplicate the existing User prompt—append only the Assistant response to that turn, then append any subsequent new turns.
- **Images & Attachments:** Copy every newly attached, generated, or referenced image/file from the appended turns into `<chat-name>_files/` (with `turn_NNN_XX_...` naming), and embed them in both the body (`height="200" style="height:auto; max-height:200px;"`) and the Table of Contents (`height="100" style="height:auto; max-height:100px;"`).
- **Header Metadata:** Update the `Agent / Model` list (if a new model was used), time span, total turn count, and last updated date in `_full.md`.
- **Table of Contents:** Add new phase heading(s) if the topic shifted, append every newly added turn (`#turn-NNN` links + `100px` thumbnails for turns with images) to the corresponding `<details>` prompt list, and update the prompt count in `<summary>`.
- **Code Index & Math:** Update the Code Index (latest version only, if applicable) and normalize `$$ ... $$` display math blocks in the newly added turns.
- **Summary, Index & Verification:** Update `_summary.md` (metadata, timeline, key takeaways, next steps) and `INDEX.md`, then re-run `scripts/verify.py` until it exits with `0`.
