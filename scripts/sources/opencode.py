"""OpenCode SQLite database source adapter (read-only)."""

from __future__ import annotations

import base64
import contextlib
import datetime as dt
import json
import os
import shutil
import sqlite3
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import quote

from sources import ExtractedConversation, RawAttachment, RawTurn, guess_ext, sanitize_filename

UNTITLED_TITLES = {"", "untitled", "untitled session", "new session"}


def default_db_path() -> Path:
    data_dir = os.environ.get("OPENCODE_DATA_DIR")
    if data_dir:
        return Path(data_dir).expanduser() / "opencode.db"
    return Path.home() / ".local" / "share" / "opencode" / "opencode.db"


def iso_from_ms(ms: Any) -> str:
    if not ms:
        return ""
    return dt.datetime.fromtimestamp(ms / 1000).astimezone().isoformat(timespec="seconds")


def parse_json(text: Any, default: Any = None) -> Any:
    if text is None:
        return default
    if isinstance(text, (dict, list)):
        return text
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return default


def model_label(model: Any) -> str:
    if isinstance(model, str):
        return model
    if not isinstance(model, dict):
        return ""
    provider = model.get("providerID") or model.get("provider") or ""
    mid = model.get("id") or model.get("modelID") or ""
    if provider and mid:
        return f"{provider}/{mid}"
    return mid or provider


def open_db_readonly(path: Path) -> tuple[sqlite3.Connection, Path | None]:
    """Open opencode.db read-only, falling back to a temp copy (with WAL/SHM)."""
    if not path.is_file():
        raise FileNotFoundError(f"OpenCode database not found: {path}")

    uri = f"file:{quote(str(path))}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("SELECT 1 FROM session_v2 LIMIT 1").fetchone()
        return conn, None
    except sqlite3.Error:
        pass

    tmp = Path(tempfile.mkdtemp(prefix="chat-to-md-db-"))
    for suffix in ("", "-wal", "-shm"):
        src = Path(f"{path}{suffix}")
        if src.is_file():
            shutil.copy2(src, tmp / src.name)
    conn = sqlite3.connect(str(tmp / path.name))
    conn.row_factory = sqlite3.Row
    conn.execute("SELECT 1 FROM session_v2 LIMIT 1").fetchone()
    return conn, tmp


def close_db(conn: sqlite3.Connection, tmp_dir: Path | None) -> None:
    with contextlib.suppress(Exception):
        conn.close()
    if tmp_dir is not None:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def session_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "title": row["title"] or "",
        "directory": row["directory"] or "",
        "agent": row["agent"] or "",
        "model": model_label(parse_json(row["model"], {})),
        "created": iso_from_ms(row["time_created"]),
        "updated": iso_from_ms(row["time_updated"]),
    }


def list_conversations(db_path: Path, limit: int = 200) -> list[dict[str, Any]]:
    if not db_path.is_file():
        return []
    conn, tmp_dir = open_db_readonly(db_path)
    try:
        rows = conn.execute(
            """
            SELECT id, title, directory, agent, model, time_created, time_updated
            FROM session_v2
            WHERE parent_id IS NULL
            ORDER BY time_updated DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [session_row_to_dict(r) for r in rows]
    finally:
        close_db(conn, tmp_dir)


def find_sessions_by_title(conn: sqlite3.Connection, title: str) -> list[dict[str, Any]]:
    escaped = title.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    rows = conn.execute(
        """
        SELECT id, title, directory, agent, model, time_created, time_updated
        FROM session_v2
        WHERE title LIKE ? ESCAPE '\\'
        ORDER BY time_updated DESC
        """,
        (f"%{escaped}%",),
    ).fetchall()
    return [session_row_to_dict(r) for r in rows]


def get_session(conn: sqlite3.Connection, session_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        """
        SELECT id, title, directory, agent, model, time_created, time_updated
        FROM session_v2 WHERE id = ?
        """,
        (session_id,),
    ).fetchone()
    return session_row_to_dict(row) if row else None


def collect_metadata_attachments(meta: dict[str, Any]) -> list[RawAttachment]:
    items: list[RawAttachment] = []
    for att in meta.get("attachments") or []:
        if not isinstance(att, dict):
            continue
        path = att.get("path") or ""
        name = att.get("name") or (Path(path).name if path else "file")
        items.append(
            RawAttachment(
                name=name,
                mime=att.get("mime") or "",
                source="attachment",
                source_path=path or None,
                missing_reason=None if path else "source path not found",
            )
        )
    return items


def collect_inline_files(data: dict[str, Any]) -> list[RawAttachment]:
    items: list[RawAttachment] = []
    for f in data.get("files") or []:
        if not isinstance(f, dict):
            continue
        name = f.get("name") or "file"
        mime = f.get("mime") or ""
        raw = f.get("data")
        if isinstance(raw, str) and raw:
            b64 = raw.split(",", 1)[1] if raw.startswith("data:") and "," in raw else raw
            try:
                blob = base64.b64decode(b64)
            except Exception as exc:
                items.append(
                    RawAttachment(
                        name=name,
                        mime=mime,
                        source="inline",
                        missing_reason=f"base64 decode failed: {exc}",
                    )
                )
                continue
            items.append(RawAttachment(name=name, mime=mime, source="inline", data=blob))
        elif f.get("path"):
            items.append(
                RawAttachment(name=name, mime=mime, source="inline", source_path=f["path"])
            )
        else:
            items.append(
                RawAttachment(
                    name=name, mime=mime, source="inline", missing_reason="inline data missing"
                )
            )
    return items


def fetch_blob_v2(
    conn: sqlite3.Connection, blob_id: str
) -> tuple[bytes | None, str, str]:
    try:
        row = conn.execute(
            """
            SELECT bv.name AS vname, bv.mime AS vmime, b.mime AS bmime, b.data AS data
            FROM blob_v2 bv LEFT JOIN blob b ON b.hash = bv.hash
            WHERE bv.id = ?
            """,
            (blob_id,),
        ).fetchone()
    except sqlite3.Error:
        return None, "", ""
    if row is None:
        return None, "", ""
    return row["data"], (row["vname"] or ""), (row["vmime"] or row["bmime"] or "")


def asset_row_to_attachment(conn: sqlite3.Connection, row: sqlite3.Row) -> RawAttachment:
    mime = row["mime"] or ""
    name = row["name"] or ""
    path = row["path"] or ""
    data: bytes | None = None
    reason: str | None = None

    if row["blob_id"]:
        bdata, bname, bmime = fetch_blob_v2(conn, row["blob_id"])
        mime = mime or bmime
        name = name or bname
        data = bdata
        if data is None:
            reason = "blob data not found"

    if data is None and path:
        return RawAttachment(
            name=name or Path(path).name, mime=mime, source="session_asset", source_path=path
        )
    if data is None and row["text"]:
        data = row["text"].encode("utf-8")
        mime = mime or "text/plain"
    if not name:
        name = f"asset_{row['seq']}_{row['position']}{guess_ext(mime)}"
    if data is None:
        reason = reason or "session_asset has no data/path"
    return RawAttachment(
        name=name,
        mime=mime,
        source="session_asset",
        source_path=path or None,
        data=data,
        missing_reason=reason,
    )


def collect_db_blobs(
    conn: sqlite3.Connection, session_id: str, message_id: str
) -> list[RawAttachment]:
    items: list[RawAttachment] = []
    try:
        asset_rows = conn.execute(
            "SELECT * FROM session_asset WHERE session_id = ? AND message_id = ? "
            "ORDER BY seq, position",
            (session_id, message_id),
        ).fetchall()
    except sqlite3.Error:
        asset_rows = []
    items.extend(asset_row_to_attachment(conn, r) for r in asset_rows)

    try:
        ref_rows = conn.execute(
            """
            SELECT br.hash, b.mime, b.data
            FROM blob_ref br JOIN blob b ON b.hash = br.hash
            WHERE br.session_id = ? AND br.message_id = ?
            ORDER BY br.seq
            """,
            (session_id, message_id),
        ).fetchall()
    except sqlite3.Error:
        ref_rows = []
    for r in ref_rows:
        mime = r["mime"] or ""
        items.append(
            RawAttachment(
                name=f"blob_{r['hash'][:8]}{guess_ext(mime)}",
                mime=mime,
                source="blob_ref",
                data=r["data"],
            )
        )

    try:
        ref_v2_rows = conn.execute(
            """
            SELECT br.blob_id, bv.name, bv.mime AS vmime, b.mime AS bmime, b.data
            FROM blob_ref_v2 br
            JOIN blob_v2 bv ON bv.id = br.blob_id
            LEFT JOIN blob b ON b.hash = bv.hash
            WHERE br.session_id = ? AND br.message_id = ?
            ORDER BY br.seq
            """,
            (session_id, message_id),
        ).fetchall()
    except sqlite3.Error:
        ref_v2_rows = []
    for r in ref_v2_rows:
        mime = r["vmime"] or r["bmime"] or ""
        name = r["name"] or f"blob_{r['blob_id'][:8]}{guess_ext(mime)}"
        items.append(
            RawAttachment(
                name=name,
                mime=mime,
                source="blob_ref_v2",
                data=r["data"],
                missing_reason=None if r["data"] is not None else "blob_v2 data not found",
            )
        )
    return items


def assistant_text_parts(
    conn: sqlite3.Connection, message_id: str, data: dict[str, Any]
) -> tuple[list[str], bool]:
    """Return (text_parts, has_tool_part) for an OpenCode assistant message."""
    parts: list[str] = []
    has_tool_part = False
    try:
        rows = conn.execute(
            "SELECT type, data FROM session_part WHERE message_id = ? ORDER BY ordinal",
            (message_id,),
        ).fetchall()
    except sqlite3.Error:
        rows = []
    for r in rows:
        if r["type"] == "tool":
            has_tool_part = True
            continue
        if r["type"] != "text":
            continue
        pdata = parse_json(r["data"], {}) or {}
        text = pdata.get("text")
        if isinstance(text, str) and text.strip():
            parts.append(text)
    if not parts:
        for p in data.get("content") or []:
            if isinstance(p, dict) and p.get("type") == "text":
                text = p.get("text")
                if isinstance(text, str) and text.strip():
                    parts.append(text)
    return parts, has_tool_part


def build_user_turn(
    conn: sqlite3.Connection, session_id: str, row: sqlite3.Row, raw_turn_num: int
) -> RawTurn:
    data = parse_json(row["data"], {}) or {}
    meta = data.get("metadata") or {}
    raw_text = data.get("text") or ""
    user_text = meta.get("displayText") or raw_text

    attachments = collect_metadata_attachments(meta)
    attachments.extend(collect_inline_files(data))
    attachments.extend(collect_db_blobs(conn, session_id, row["id"]))

    return RawTurn(
        raw_turn=raw_turn_num,
        user_time=iso_from_ms(row["time_created"]),
        user_text=user_text,
        attachments=attachments,
        raw_user_text=raw_text,
    )


def group_session_turns(
    conn: sqlite3.Connection,
    session_id: str,
    include_commentary: bool = False,
) -> list[RawTurn]:
    msg_rows = conn.execute(
        """
        SELECT id, type, seq, time_created, data
        FROM session_message
        WHERE session_id = ?
        ORDER BY seq
        """,
        (session_id,),
    ).fetchall()

    raw_turns: list[RawTurn] = []
    cur: RawTurn | None = None
    for row in msg_rows:
        mtype = row["type"]
        if mtype == "user":
            cur = build_user_turn(conn, session_id, row, len(raw_turns) + 1)
            raw_turns.append(cur)
        elif mtype == "assistant" and cur is not None:
            data = parse_json(row["data"], {}) or {}
            texts, has_tool_part = assistant_text_parts(conn, row["id"], data)
            if not texts:
                continue
            finish = str(data.get("finish") or data.get("finishReason") or "").lower()
            is_commentary = finish in ("tool-calls", "tool_calls") or has_tool_part
            if not include_commentary and is_commentary:
                continue
            agent = data.get("agent") or ""
            model = model_label(data.get("model"))
            msg_time = iso_from_ms(row["time_created"])
            phase = "commentary" if is_commentary else "final_answer"
            for text in texts:
                cur.assistant.append(
                    {
                        "time": msg_time,
                        "agent": agent,
                        "model": model,
                        "phase": phase,
                        "text": text,
                    }
                )
    return raw_turns


def extract_conversation(
    session_id: str | None,
    title: str | None,
    db_path: Path,
    include_commentary: bool = False,
) -> tuple[ExtractedConversation | None, list[dict[str, Any]] | None]:
    """Extract an OpenCode session. Returns (conversation, None) or (None, candidates)."""
    if not session_id and not title:
        raise ValueError("Specify --list, --conversation <ses_...>, or --title <query>.")

    conn, tmp_dir = open_db_readonly(db_path)
    try:
        if session_id:
            session = get_session(conn, session_id.strip())
            if session is None:
                raise FileNotFoundError(f"OpenCode session not found: {session_id}")
        else:
            matches = find_sessions_by_title(conn, (title or "").strip())
            if not matches:
                raise FileNotFoundError(f"no OpenCode session title matches: {title}")
            if len(matches) > 1:
                return None, matches
            session = matches[0]

        raw_turns = group_session_turns(
            conn, session["id"], include_commentary=include_commentary
        )
        raw_title = (session.get("title") or "").strip()
        suggested = sanitize_filename(raw_title) if raw_title.lower() not in UNTITLED_TITLES else ""

        metadata = dict(session)
        metadata["db_path"] = str(db_path)
        return (
            ExtractedConversation(
                source="opencode",
                conv_id=session["id"],
                metadata=metadata,
                raw_turns=raw_turns,
                suggested_name=suggested,
            ),
            None,
        )
    finally:
        close_db(conn, tmp_dir)
