[English](./README.md) | [日本語](./README.ja.md) | 简体中文

# chat-to-md

一款支持 **Antigravity**、**OpenCode**、**Codex** 和 **Claude Code** 的多智能体技能（Skill），用于将对话记录转换为结构化、便于迁移与查阅的 Markdown 归档。

## 主要功能

- **完整记录（`<chat-name>_full.md`）**
  - 按时间顺序保留用户与助手的原始措辞与代码，附带按阶段分组的可折叠目录（TOC）和代码索引。

  > <a href="./assets/screenshot_full_toc_en.png"><img src="./assets/screenshot_full_toc_en.png" alt="完整记录的目录与可折叠提问列表" height="200" style="height:auto; max-height:200px;"></a>

- **结构化摘要（`<chat-name>_summary.md`）**
  - 汇总元信息、讨论概览、带轮次编号的分阶段时间线、核心概念与踩坑备忘，以及待办问题与下一步计划。

  > <a href="./assets/screenshot_summary_en.png"><img src="./assets/screenshot_summary_en.png" alt="结构化摘要" height="200" style="height:auto; max-height:200px;"></a>

- **媒体与附件打包（`<chat-name>_files/`）**
  - 将引用的、生成的、内联 Base64 以及数据库 BLOB 中的图片和附件按轮次编号复制到 Markdown 同级目录，并以可点击查看原图的缩略图展示。

  > <a href="./assets/screenshot_body_image_en.png"><img src="./assets/screenshot_body_image_en.png" alt="内嵌图片缩略图的正文轮次" height="200" style="height:auto; max-height:200px;"></a>

- **索引文件（`INDEX.md`）**
  - 默认自动创建并更新 `chats/INDEX.md`，同时保留你手动调整的分组结构。

  > <a href="./assets/screenshot_index_en.png"><img src="./assets/screenshot_index_en.png" alt="对话归档索引（INDEX.md）" height="200" style="height:auto; max-height:200px;"></a>

- **其他特性**
  - **KaTeX / LaTeX 公式规范化：** 将代码块之外的 `\(...\)` / `\[...\]`（常见于 ChatGPT / Codex 输出）转换为 `$...$` / `$$...$$`，并自动对齐所有 `$$ ... $$` 公式块的缩进与前后空行。
  - **增量更新：** 仅追加最新轮次，保留已有正文和手动编辑内容（支持对上次未完结的最后一轮进行补全）。
  - **自动匹配对话语言：** 标题、标签与摘要会自动跟随原对话的语言（例如中文、英文或日文）。
  - **外部 Markdown 聊天记录导入：** 支持将外部导出的 Markdown 对话记录原样重排为统一的 `_full.md` / `_summary.md` 归档结构。
  - **多智能体支持（Antigravity、OpenCode、Codex 与 Claude Code）：** 内置模块化零依赖适配器（`scripts/sources/`），自动识别桌面端 / IDE / CLI；默认仅提取最终回答（可选 `--include-commentary`），并以严格只读方式访问 OpenCode SQLite 数据库。

## 运行环境

- **必需：** Antigravity、OpenCode、Codex 或 Claude Code（桌面应用 / CLI）。
- **推荐：** **Python 3.9+**（仅使用标准库，无需 `pip install` 或 `uv`）。当环境中有 Python 时，技能会自动调用内置的 `scripts/extract.py` 和 `scripts/verify.py`，在长对话中实现更快、更省 Token、确定性的提取与校验。

## 安装

### 方式 1：通过 AI 智能体直接安装（推荐）

将以下提示词粘贴到 **Antigravity**、**OpenCode** *（请先切换至 **Build 模式**）*、**Codex** 或 **Claude Code** 中：

```text
请从 https://github.com/hfukumori/chat-to-md 将 chat-to-md 技能安装到当前智能体的全局技能目录中，路径请参考其 README.md。
```

### 方式 2：手动安装（CLI）

将本仓库克隆到对应智能体的全局技能目录：

| 智能体 | 全局技能目录（macOS / Linux） | Windows（PowerShell） |
| :--- | :--- | :--- |
| **Antigravity** | `~/.gemini/config/skills/chat-to-md` | `$env:USERPROFILE\.gemini\config\skills\chat-to-md` |
| **OpenCode** | `~/.config/opencode/skills/chat-to-md` | `$env:USERPROFILE\.config\opencode\skills\chat-to-md` |
| **Codex** | `~/.codex/skills/chat-to-md` | `$env:USERPROFILE\.codex\skills\chat-to-md` |
| **Claude Code** | `~/.claude/skills/chat-to-md` | `$env:USERPROFILE\.claude\skills\chat-to-md` |

```bash
# 示例：将 <target-dir> 替换为上表中对应的路径
git clone https://github.com/hfukumori/chat-to-md.git <target-dir>
```

*（在 macOS / Linux 上同时使用多个智能体？只需克隆一次，其余通过软链接共享，这样一次 `git pull` 即可全部更新：）*

```bash
# 仅运行你需要额外启用的智能体对应的行（以下以复用 Antigravity 安装目录为例）：

# 同时在 OpenCode 中使用
ln -s ~/.gemini/config/skills/chat-to-md ~/.config/opencode/skills/chat-to-md

# 同时在 Codex 中使用
ln -s ~/.gemini/config/skills/chat-to-md ~/.codex/skills/chat-to-md

# 同时在 Claude Code 中使用
ln -s ~/.gemini/config/skills/chat-to-md ~/.claude/skills/chat-to-md
```

### 更新

```bash
git -C <target-dir> pull
```

## 使用方法

直接在 Antigravity、OpenCode、Codex 或 Claude Code 的对话中用自然语言提出需求即可：

- 「把这段对话导出为 Markdown。」
- 「将当前对话归档为 `my-topic`。」
- 「把最新轮次增量更新到 `chats/my-topic_full.md` 和 `_summary.md`。」
- 「将对话 `<conversation-id>`（或 OpenCode 会话 `ses_...`）转换为 Markdown。」
- 「归档标题为 `Muse Glimmer` 的 OpenCode 会话。」
- 「把 `~/Downloads/exported-chat.md` 转换为带目录的 `_full.md` 和 `_summary.md`。」
- 「导出这段对话，并生成一份故障排查指南。」 *（按工具/领域分组生成 `<chat-name>_troubleshooting.md`，包含轮次链接、现象、根因与解决方案）*

### 排除特定轮次

在任意提示词开头加上以下任一标签（不区分大小写，`-` 与 `_` 互通），即可将该轮提问与回答一并排除在归档之外：

`[nolog]` · `[meta]` · `[noarchive]` · `[skip]` · `[ignore]` · `[offrecord]` · `[private]`

归档/导出请求本身以及关于记录规则的元讨论也会自动排除。

## 输出目录结构

默认保存在工作区根目录的 `chats/` 下（也可自定义指定路径）：

```text
<workspace-root>/
└── chats/
    ├── INDEX.md                        # 自动创建并更新的归档索引
    ├── <chat-name>_full.md             # 带目录、锚点与缩略图的完整记录
    ├── <chat-name>_summary.md          # 结构化摘要与时间线
    ├── <chat-name>_troubleshooting.md  # 可选：仅在明确要求时生成
    └── <chat-name>_files/              # 复制保存的图片与附件
        └── turn_001_01_image.png
```

## 浏览归档

生成的文件使用了可折叠 `<details>` 区块、文内锚点、相对路径图片缩略图以及 KaTeX 数学公式（`$$ ... $$`），可在以下工具中良好渲染：

- **Antigravity IDE / VS Code** — 使用 Markdown 预览（`Cmd+Shift+V` / `Ctrl+Shift+V`）直接查看。在 VS Code 中，安装 *Markdown Preview Enhanced* 等公式扩展即可获得完整的 KaTeX 渲染效果。
- **GitHub** — 推送至私有或公开仓库后，可直接原生渲染 `<details>` 折叠块、锚点跳转、缩略图与数学公式（同样支持移动端浏览）。
- **Obsidian** — 将仓库（或 `chats/` 目录）作为 Vault 打开，即可享受本地全文检索、`_summary.md` 与 `_full.md` 间的双向跳转，以及公式与缩略图渲染。

由于所有内容均为纯 Markdown 文件，你也可以直接使用 `ripgrep` 等工具进行检索，或直接纳入 RAG 知识库与后续 AI 会话的上下文中。

## 许可证

[MIT](./LICENSE)
