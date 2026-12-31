[English](./README.md) | 日本語

# chat-to-md

**Antigravity**・**OpenCode**・**Codex**・**Claude Code**（デスクトップアプリ / VS Code 拡張 / CLI）のローカル会話トランスクリプトを、閲覧・再利用しやすい Markdown アーカイブへ変換・差分更新するためのマルチエージェント対応スキルです。

## 主な機能

- **全文ログ（`<チャット名>_full.md`）**
  - ツールログ・内部思考・アーカイブ依頼・`[nolog]`/`[meta]` 発言を除外し、原文とコードを保った時系列ログをフェーズ別折り畳み目次（`#turn-NNN`）と最新版の提示コード一覧（`#code-tXXX-YY`）付きで生成します。

  > <a href="./assets/screenshot_full_toc_ja.jpg"><img src="./assets/screenshot_full_toc_ja.jpg" alt="全文ログの目次と折り畳み質問一覧" height="200" style="height:auto; max-height:200px;"></a>

- **構造化サマリー（`<チャット名>_summary.md`）**
  - メタ情報、議論の概要、ターン番号付きフェーズ別タイムライン、重要コンセプト・ハマりどころ備忘録、残課題・次のステップをまとめます。

  > <a href="./assets/screenshot_summary_ja.png"><img src="./assets/screenshot_summary_ja.png" alt="構造化サマリー" height="200" style="height:auto; max-height:200px;"></a>

- **画像・添付ファイルの同梱（`<チャット名>_files/`）**
  - 添付・生成・Base64・DB BLOB の画像やファイルをターン番号付き（`turn_NNN_XX_...`）で同梱し、クリックで原寸が開くサムネイル（本文 `200px` / 目次 `100px`）で表示します。

  > <a href="./assets/screenshot_body_image_ja.jpg"><img src="./assets/screenshot_body_image_ja.jpg" alt="画像サムネイル付き本文ターン" height="200" style="height:auto; max-height:200px;"></a>

- **索引ファイル（`INDEX.md`）**
  - デフォルトで `chats/INDEX.md` を自動生成・更新し、既存の手動セクション構成も維持します。

  > <a href="./assets/screenshot_index_ja.png"><img src="./assets/screenshot_index_ja.png" alt="チャットアーカイブ索引 INDEX.md" height="200" style="height:auto; max-height:200px;"></a>

- **KaTeX / LaTeX 数式の正規化**
  - コードブロック外の `\(...\)`・`\[...\]`（ChatGPT / Codex 出力に多い記法）を `$...$`・`$$...$$` へ変換し、`$$ ... $$` ブロックのインデントと前後空行を自動整形します。
- **差分更新（インクリメンタル追記）**
  - 既存の本文や手動編集を壊さず最終ターン以降の差分だけを追記します（応答途中で保存した最終ターンへの追記にも対応）。
- **会話言語への自動追従**
  - 見出し・ラベル・サマリーを元の会話（または依頼）の言語（日本語・英語など）に自動で合わせます。
- **外部エクスポート済み Markdown チャットログの取り込み**
  - 外部出力の Markdown チャットログも原文のまま目次・アンカー・KaTeX 整形付きの `_full.md` / `_summary.md` へ変換できます。
- **マルチエージェント対応（Antigravity / OpenCode / Codex / Claude Code）**
  - ゼロ依存のソース別アダプタ（`scripts/sources/`）で自動判別し、全エージェント共通で最終回答のみをデフォルト抽出（`--include-commentary` 対応）、OpenCode DB は読み取り専用で安全に参照します。

## 動作環境

- **必須:** Antigravity、OpenCode、Codex、または Claude Code（デスクトップアプリ / CLI）。OpenCode で Python 不在時は `opencode session export` へフォールバックします。
- **推奨:** **Python 3.9 以上**（標準ライブラリのみ・`pip install` や `uv` は不要）。Python が利用できる環境では、同梱の補助スクリプト（`scripts/extract.py` / `scripts/verify.py`）を自動で使用し、長い会話でも高速・省トークン・高精度に抽出と検証を行えます。

## インストール

### Antigravity

#### 方法 1: Antigravity から直接インストール（おすすめ）

チャット上でそのまま依頼します。

> 「`https://github.com/hfukumori/chat-to-md` から `chat-to-md` スキルをグローバルスキルディレクトリ（`~/.gemini/config/skills/chat-to-md`）にインストールして」

#### 方法 2: 手動（CLI）

**macOS / Linux:**

```bash
git clone https://github.com/hfukumori/chat-to-md.git ~/.gemini/config/skills/chat-to-md
```

**Windows（PowerShell）:**

```powershell
git clone https://github.com/hfukumori/chat-to-md.git "$env:USERPROFILE\.gemini\config\skills\chat-to-md"
```

### OpenCode

#### 方法 1: OpenCode から直接インストール（おすすめ）

OpenCode を **Build モード** にして、チャット上でそのまま依頼します。

> 「`https://github.com/hfukumori/chat-to-md` から `chat-to-md` スキルをグローバルスキルディレクトリ（`~/.config/opencode/skills/chat-to-md`）にインストールして」

#### 方法 2: 手動（CLI）

**macOS / Linux:**

```bash
git clone https://github.com/hfukumori/chat-to-md.git ~/.config/opencode/skills/chat-to-md
```

*（すでに Antigravity 用にインストールしている場合、シンボリックリンクにしておくと1回の `git pull` で両方を同時に更新できます）*

```bash
mkdir -p ~/.config/opencode/skills
ln -s ~/.gemini/config/skills/chat-to-md ~/.config/opencode/skills/chat-to-md
```

### Codex（デスクトップアプリ / CLI）

#### 方法 1: Codex から直接インストール（おすすめ）

チャット上でそのまま依頼します。

> 「`https://github.com/hfukumori/chat-to-md` から `chat-to-md` スキルをグローバルスキルディレクトリ（`~/.codex/skills/chat-to-md`）にインストールして」

#### 方法 2: 手動（CLI）

**macOS / Linux:**

```bash
git clone https://github.com/hfukumori/chat-to-md.git ~/.codex/skills/chat-to-md
```

*（すでに Antigravity 用にインストールしている場合、シンボリックリンクにしておくと1回の `git pull` でまとめて更新できます）*

```bash
mkdir -p ~/.codex/skills
ln -s ~/.gemini/config/skills/chat-to-md ~/.codex/skills/chat-to-md
```

### Claude Code（デスクトップアプリ / CLI）

#### 方法 1: Claude Code から直接インストール（おすすめ）

チャット上でそのまま依頼します。

> 「`https://github.com/hfukumori/chat-to-md` から `chat-to-md` スキルをグローバルスキルディレクトリ（`~/.claude/skills/chat-to-md`）にインストールして」

#### 方法 2: 手動（CLI）

**macOS / Linux:**

```bash
git clone https://github.com/hfukumori/chat-to-md.git ~/.claude/skills/chat-to-md
```

*（すでに Antigravity 用にインストールしている場合、シンボリックリンクにしておくと1回の `git pull` でまとめて更新できます）*

```bash
mkdir -p ~/.claude/skills
ln -s ~/.gemini/config/skills/chat-to-md ~/.claude/skills/chat-to-md
```

### アップデート

```bash
git -C ~/.gemini/config/skills/chat-to-md pull
# OpenCode / Codex / Claude Code 単体で clone した場合:
git -C ~/.config/opencode/skills/chat-to-md pull
git -C ~/.codex/skills/chat-to-md pull
git -C ~/.claude/skills/chat-to-md pull
```

## 使い方

Antigravity・OpenCode・Codex・Claude Code のチャット上でそのまま依頼するだけで発火します。

- 「このチャットを Markdown 化して」
- 「この会話を `my-topic` という名前でアーカイブして」
- 「`chats/my-topic_full.md` と `_summary.md` に最新ターンを差分追記して」
- 「会話 ID `<conversation-id>`（または OpenCode セッション `ses_...`）を Markdown に変換して」
- 「タイトルに `Muse Glimmer` を含む OpenCode セッションをアーカイブして」
- 「`~/Downloads/exported-chat.md` を目次付きの `_full.md` と `_summary.md` に変換して」
- 「このチャットをアーカイブして、トラブルシュート集も作って」 *(ツール・領域別に症状・原因・解決策とターンリンクをまとめた `<チャット名>_トラブルシュート.md` を生成)*

### 特定のターンをログから除外する

プロンプトの先頭に以下のいずれかのタグを付けると、その質問と回答の両方がアーカイブから除外されます（大文字・小文字の区別なし、`-` と `_` は互換）。

`[nolog]` · `[meta]` · `[noarchive]` · `[skip]` · `[ignore]` · `[offrecord]` · `[private]`

アーカイブ実行の依頼ターンや、ログ除外ルール自体についてのメタ発言も自動で除外されます。

## 出力構成

デフォルトではワークスペースルートの `chats/` に保存されます（別パスを指定した場合はそちらを優先）。

```text
<workspace-root>/
└── chats/
    ├── INDEX.md                      # 自動生成・更新されるチャット一覧索引
    ├── <チャット名>_full.md           # 目次・アンカー・サムネイル付き全文ログ
    ├── <チャット名>_summary.md        # 構造化サマリー・タイムライン
    ├── <チャット名>_トラブルシュート.md  # オプション：明示指定時のみ生成
    └── <チャット名>_files/            # コピーされた画像・添付ファイル
        └── turn_001_01_image.png
```

## アーカイブの閲覧方法

出力される Markdown は折り畳み（`<details>`）・ページ内アンカー・相対パスのサムネイル画像・KaTeX 数式（`$$ ... $$`）を活用しており、以下の環境できれいに閲覧できます。

- **Antigravity IDE / VS Code** — Markdown プレビュー（`Cmd+Shift+V` / `Ctrl+Shift+V`）でそのまま閲覧できます（VS Code で数式を表示する場合は *Markdown Preview Enhanced* 等の拡張機能があると万全です）。
- **GitHub** — プライベート／パブリックリポジトリに push しておけば、ブラウザ（スマホ含む）から折り畳み・アンカー・画像・数式がそのまま標準描画されます。
- **Obsidian** — リポジトリ（または `chats/`）を Vault として開くと、ローカル完結で全文検索・`_summary.md` / `_full.md` 間のリンク移動・数式やサムネイル表示が使えます。

プレーンな Markdown ファイルとして保存されるため、`ripgrep` での横断検索やローカル RAG・別チャットへのコンテキスト再利用にもそのまま活用できます。

## ライセンス

[MIT](./LICENSE)
