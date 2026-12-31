English | [日本語](./README.ja.md)

# chat-to-md

A multi-agent skill for **Antigravity**, **OpenCode**, **Codex**, and **Claude Code** (Desktop App / VS Code Extension / CLI) that converts and incrementally updates local conversation transcripts into structured, portable Markdown archives.

## Features

- **Full Transcript (`<chat-name>_full.md`)**
  - Chronological User/Assistant turns preserving wording and code verbatim, with phase-based collapsible TOC (`#turn-NNN`), latest-only Code Index (`#code-tXXX-YY`), and automatic exclusion of tool logs, reasoning, archive requests, and `[nolog]`/`[meta]` turns.

  > <a href="./assets/screenshot_full_toc_en.png"><img src="./assets/screenshot_full_toc_en.png" alt="Full transcript table of contents and collapsible prompt list" height="200" style="height:auto; max-height:200px;"></a>

- **Structured Summary (`<chat-name>_summary.md`)**
  - Metadata, overview, phase-by-phase timeline with turn numbers, key concepts/pitfalls, and open issues / next steps.

  > <a href="./assets/screenshot_summary_en.png"><img src="./assets/screenshot_summary_en.png" alt="Structured summary" height="200" style="height:auto; max-height:200px;"></a>

- **Portable Media & Attachments (`<chat-name>_files/`)**
  - Copies referenced, generated, inline Base64, and DB BLOB files alongside the Markdown (`turn_NNN_XX_...`) and renders clickable thumbnails (`200px` body / `100px` TOC).

  > <a href="./assets/screenshot_body_image_en.png"><img src="./assets/screenshot_body_image_en.png" alt="Turn with embedded image thumbnail" height="200" style="height:auto; max-height:200px;"></a>

- **Index File (`INDEX.md`)**
  - Automatically creates and updates `chats/INDEX.md` by default while preserving your manual section layout.

  > <a href="./assets/screenshot_index_en.png"><img src="./assets/screenshot_index_en.png" alt="Chat archive index (INDEX.md)" height="200" style="height:auto; max-height:200px;"></a>

- **KaTeX / LaTeX Normalization**
  - Converts `\(...\)` / `\[...\]` delimiters (common in ChatGPT/Codex) to `$...$` / `$$...$$` outside code blocks and aligns indentation and blank lines on all `$$ ... $$` blocks.
- **Incremental Updates**
  - Appends only new turns while preserving existing text and manual edits (including completing an open last turn).
- **Language-Aware Output**
  - Matches headings, labels, and summaries to the language of the source conversation (e.g., English or Japanese).
- **External Markdown Chat Log Import**
  - Reformats externally exported Markdown chat logs into the same `_full.md` / `_summary.md` archive structure verbatim.
- **Multi-Agent Support (Antigravity, OpenCode, Codex & Claude Code)**
  - Modular zero-dependency adapters (`scripts/sources/`) with auto-detection across Desktop App / IDE / CLI, final-answer-only default (`--include-commentary` optional), and strictly read-only OpenCode SQLite access.

## Requirements

- **Required:** Antigravity, OpenCode, Codex, or Claude Code (Desktop App / CLI). OpenCode falls back to `opencode session export` if Python is unavailable.
- **Recommended:** **Python 3.9+** (standard library only — no `pip install` or `uv` needed). When Python is available, the skill automatically uses the bundled `scripts/extract.py` and `scripts/verify.py` for faster, lower-token, deterministic extraction and verification on long conversations.

## Installation

### Antigravity

#### Option 1: Install via Antigravity (Recommended)

Paste this prompt into Antigravity:

> *"Install the `chat-to-md` skill from `https://github.com/hfukumori/chat-to-md` into my global skills directory (`~/.gemini/config/skills/chat-to-md`)."*

#### Option 2: Manual CLI

**macOS / Linux:**

```bash
git clone https://github.com/hfukumori/chat-to-md.git ~/.gemini/config/skills/chat-to-md
```

**Windows (PowerShell):**

```powershell
git clone https://github.com/hfukumori/chat-to-md.git "$env:USERPROFILE\.gemini\config\skills\chat-to-md"
```

### OpenCode

#### Option 1: Install via OpenCode (Recommended)

Switch OpenCode to **Build mode** and paste this prompt:

> *"Install the `chat-to-md` skill from `https://github.com/hfukumori/chat-to-md` into my global skills directory (`~/.config/opencode/skills/chat-to-md`)."*

#### Option 2: Manual CLI

**macOS / Linux:**

```bash
git clone https://github.com/hfukumori/chat-to-md.git ~/.config/opencode/skills/chat-to-md
```

*(If you already installed it for Antigravity, you can also symlink it so a single `git pull` updates both:)*

```bash
mkdir -p ~/.config/opencode/skills
ln -s ~/.gemini/config/skills/chat-to-md ~/.config/opencode/skills/chat-to-md
```

### Codex (Desktop App / CLI)

#### Option 1: Install via Codex (Recommended)

Paste this prompt into Codex:

> *"Install the `chat-to-md` skill from `https://github.com/hfukumori/chat-to-md` into my global skills directory (`~/.codex/skills/chat-to-md`)."*

#### Option 2: Manual CLI

**macOS / Linux:**

```bash
git clone https://github.com/hfukumori/chat-to-md.git ~/.codex/skills/chat-to-md
```

*(If you already installed it for Antigravity, you can symlink it so a single `git pull` updates all agents:)*

```bash
mkdir -p ~/.codex/skills
ln -s ~/.gemini/config/skills/chat-to-md ~/.codex/skills/chat-to-md
```

### Claude Code (Desktop App / CLI)

#### Option 1: Install via Claude Code (Recommended)

Paste this prompt into Claude Code:

> *"Install the `chat-to-md` skill from `https://github.com/hfukumori/chat-to-md` into my global skills directory (`~/.claude/skills/chat-to-md`)."*

#### Option 2: Manual CLI

**macOS / Linux:**

```bash
git clone https://github.com/hfukumori/chat-to-md.git ~/.claude/skills/chat-to-md
```

*(If you already installed it for Antigravity, you can symlink it so a single `git pull` updates all agents:)*

```bash
mkdir -p ~/.claude/skills
ln -s ~/.gemini/config/skills/chat-to-md ~/.claude/skills/chat-to-md
```

### Updating

```bash
git -C ~/.gemini/config/skills/chat-to-md pull
# or for standalone OpenCode / Codex / Claude Code installs:
git -C ~/.config/opencode/skills/chat-to-md pull
git -C ~/.codex/skills/chat-to-md pull
git -C ~/.claude/skills/chat-to-md pull
```

## Usage

Ask Antigravity, OpenCode, Codex, or Claude Code naturally in chat:

- *"Export this chat to Markdown."*
- *"Archive this conversation as `my-topic`."*
- *"Update `chats/my-topic_full.md` and `_summary.md` with the new turns."*
- *"Convert conversation `<conversation-id>` (or OpenCode session `ses_...`) to Markdown."*
- *"Archive the OpenCode session titled `Muse Glimmer`."*
- *"Convert `~/Downloads/exported-chat.md` into `_full.md` with a Table of Contents and summary."*
- *"Export this chat and also generate a troubleshooting guide."* *(creates `<chat-name>_troubleshooting.md` grouped by tool/domain with turn links, symptoms, root causes, and resolutions)*

### Excluding Specific Turns

Prefix any prompt with one of the following tags (case-insensitive; `-` and `_` are interchangeable) to omit both the prompt and its response from the archive:

`[nolog]` · `[meta]` · `[noarchive]` · `[skip]` · `[ignore]` · `[offrecord]` · `[private]`

Archive/export requests and meta discussions about logging rules are also excluded automatically.

## Output Structure

By default, files are saved under `chats/` at the workspace root (or any path you specify):

```text
<workspace-root>/
└── chats/
    ├── INDEX.md                        # Auto-created & updated index of archived chats
    ├── <chat-name>_full.md             # Full transcript with TOC, anchors & thumbnails
    ├── <chat-name>_summary.md          # Structured summary & timeline
    ├── <chat-name>_troubleshooting.md  # Optional: generated only when requested
    └── <chat-name>_files/              # Copied images and attachments
        └── turn_001_01_image.png
```

## Viewing the Archives

The generated files use collapsible `<details>` blocks, internal anchors, relative image thumbnails, and KaTeX math (`$$ ... $$`), which render cleanly in:

- **Antigravity IDE / VS Code** — Open in Markdown Preview (`Cmd+Shift+V` / `Ctrl+Shift+V`). For VS Code, a math extension such as *Markdown Preview Enhanced* enables full KaTeX rendering.
- **GitHub** — Push to a private or public repository to browse with native `<details>`, anchor links, thumbnails, and math rendering (including on mobile).
- **Obsidian** — Open your repository (or `chats/`) as a vault for local full-text search, cross-linking between `_summary.md` and `_full.md`, and math/thumbnail rendering.

Because everything is plain Markdown, archives can also be searched with tools like `ripgrep` or indexed directly into RAG pipelines and future AI sessions.

## License

[MIT](./LICENSE)
