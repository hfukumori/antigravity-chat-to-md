English | [日本語](./README.ja.md)

# antigravity-chat-to-md

An Antigravity skill that converts and incrementally updates local conversation transcripts into structured, portable Markdown archives.

## Features

- **Full Transcript (`<chat-name>_full.md`)**
  - Chronological User/Assistant turns (`Turn 1` – `Turn N`) with raw tool logs, internal system messages, archive requests, and `[nolog]` / `[meta]` turns automatically excluded.
  - Phase-based **Table of Contents** with collapsible `<details>` prompt lists linked to `#turn-NNN` anchors.
  - **Code Index** (included only when implementation code is present): a collapsible 3-column table linking to the latest version of each code snippet (`#code-tXXX-YY`).
  - Preserves original wording and code verbatim.
- **Structured Summary (`<chat-name>_summary.md`)**
  - Metadata, overview, phase-by-phase timeline with turn numbers, key concepts/pitfalls, and open issues / next steps.
- **Portable Media & Attachments (`<chat-name>_files/`)**
  - Copies referenced/attached/generated images and files alongside the Markdown with turn-numbered filenames (e.g., `turn_033_01_IMG_0421.png`).
  - Renders clickable side-by-side thumbnails capped at `200px` height in the body and `100px` in the TOC (never upscaled).
- **KaTeX / LaTeX Normalization**
  - Aligns indentation and ensures surrounding blank lines on all `$$ ... $$` display math blocks to prevent KaTeX parse errors inside lists.
- **Incremental Updates**
  - Appends only new turns since the last archive while preserving existing body text and manual edits.
- **Language-Aware Output**
  - Matches headings, labels, and summaries to the language of the source conversation (e.g., English or Japanese).
- **Index File (`INDEX.md`)**
  - Automatically creates and maintains `chats/INDEX.md` by default. If you already have an `INDEX.md` (in `chats/` or at the repository root), it updates it without altering your manual section layout.

## Installation

Clone this repository into your Antigravity skills directory:

```bash
git clone https://github.com/hfukumori/antigravity-chat-to-md.git ~/.gemini/config/skills/chat-to-md
```

To update later:

```bash
git -C ~/.gemini/config/skills/chat-to-md pull
```

## Usage

Ask Antigravity naturally in chat:

- *"Export this chat to Markdown."*
- *"Archive this conversation as `my-topic`."*
- *"Update `chats/my-topic_full.md` and `_summary.md` with the new turns."*
- *"Convert conversation `<conversation-id>` to Markdown."*

## Output Structure

By default, files are saved under `chats/` at the workspace root (or any path you specify):

```text
<workspace-root>/
└── chats/
    ├── INDEX.md                  # Auto-created & updated (or updates repo-root INDEX.md if present)
    ├── <chat-name>_full.md       # Full transcript with TOC, anchors & thumbnails
    ├── <chat-name>_summary.md    # Structured summary & timeline
    └── <chat-name>_files/        # Copied images and attachments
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
