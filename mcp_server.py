"""MCP server exposing Telegram tools to Claude Code.

Run: python mcp_server.py
Uses stdio transport (standard for MCP clients).
"""
import asyncio
import json as _json
import logging
from typing import Any

from mcp.server import Server
from mcp import stdio_server
from mcp.types import Tool, TextContent

from config import load_config
from db import (
    init_db, connect,
    add_chat as db_add_chat, remove_chat as db_remove_chat,
    list_chats as db_list_chats, set_chat_enabled,
    update_manual_prompt, get_chat as db_get_chat,
    insert_message, get_recent_messages, get_message,
    enqueue_pending, list_pending, mark_pending_processing,
    mark_pending_done as db_mark_pending_done,
    mark_pending_skipped as db_mark_pending_skipped,
    enqueue_outgoing, list_chat_notes as db_list_chat_notes,
    add_chat_note as db_add_chat_note,
    update_chat_note as db_update_chat_note,
    delete_chat_note as db_delete_chat_note,
    set_setting as db_set_setting, get_setting as db_get_setting,
)


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
log = logging.getLogger("mcp_server")


server = Server("telegram-mcp")
_cfg = None  # Initialized in main()


# --- Chat management handlers ---

async def tool_list_active_chats(cfg, args: dict) -> str:
    chats = db_list_chats(cfg.db_path, include_disabled=args.get("include_disabled", False))
    return _json.dumps(chats, default=str)


async def tool_add_chat(cfg, args: dict) -> str:
    db_add_chat(
        cfg.db_path,
        chat_id=int(args["chat_id"]),
        title=args["title"],
        type_=args["type"],
        manual_prompt=args.get("manual_prompt"),
    )
    return _json.dumps({"ok": True, "chat_id": int(args["chat_id"])})


async def tool_remove_chat(cfg, args: dict) -> str:
    db_remove_chat(cfg.db_path, int(args["chat_id"]))
    return _json.dumps({"ok": True})


async def tool_pause_chat(cfg, args: dict) -> str:
    set_chat_enabled(cfg.db_path, int(args["chat_id"]), False)
    return _json.dumps({"ok": True})


async def tool_resume_chat(cfg, args: dict) -> str:
    set_chat_enabled(cfg.db_path, int(args["chat_id"]), True)
    return _json.dumps({"ok": True})


# --- Pending queue handlers ---

def _build_reply_thread(db_path: str, chat_id: int, root_msg_id: int, depth_limit: int = 10) -> list[dict]:
    """Walk up reply_to chain starting from root_msg_id, return oldest -> newest."""
    chain: list[dict] = []
    current_id = root_msg_id
    for _ in range(depth_limit):
        msg = get_message(db_path, chat_id, current_id)
        if msg is None:
            break
        chain.append(msg)
        if msg["reply_to"] is None:
            break
        current_id = msg["reply_to"]
    return list(reversed(chain))


async def tool_get_pending_messages(cfg, args: dict) -> str:
    limit = int(args.get("limit", 10))
    pending_rows = list_pending(cfg.db_path, limit=limit)

    result = []
    for pr in pending_rows:
        chat = db_get_chat(cfg.db_path, pr["chat_id"])
        if chat is None:
            continue
        notes = [n["note"] for n in db_list_chat_notes(cfg.db_path, pr["chat_id"])]

        trigger_msg = get_message(cfg.db_path, pr["chat_id"], pr["message_id"])

        context = get_recent_messages(cfg.db_path, pr["chat_id"], limit=cfg.context_window_size)
        context = list(reversed(context))

        reply_thread = []
        if pr["trigger_type"] == "reply" and trigger_msg and trigger_msg["reply_to"]:
            reply_thread = _build_reply_thread(cfg.db_path, pr["chat_id"], trigger_msg["reply_to"])

        result.append({
            "pending_id": pr["id"],
            "trigger_type": pr["trigger_type"],
            "chat": {
                "id": chat["chat_id"],
                "title": chat["title"],
                "type": chat["type"],
                "manual_prompt": chat["manual_prompt"],
                "notes": notes,
            },
            "trigger_message": trigger_msg,
            "context": context,
            "reply_thread": reply_thread,
        })

    return _json.dumps(result, default=str)


async def tool_send_reply(cfg, args: dict) -> str:
    pending_id = int(args["pending_id"])
    text = args["text"]

    with connect(cfg.db_path) as conn:
        pr = conn.execute(
            "SELECT chat_id, message_id FROM pending_replies WHERE id = ?",
            (pending_id,),
        ).fetchone()
    if pr is None:
        return _json.dumps({"error": f"pending_id {pending_id} not found"})

    mark_pending_processing(cfg.db_path, pending_id)
    out_id = enqueue_outgoing(
        cfg.db_path,
        chat_id=pr["chat_id"],
        text=text,
        reply_to=pr["message_id"],
        pending_id=pending_id,
    )
    return _json.dumps({"ok": True, "outgoing_id": out_id})


async def tool_send_proactive(cfg, args: dict) -> str:
    chat_id = int(args["chat_id"])
    text = args["text"]
    out_id = enqueue_outgoing(cfg.db_path, chat_id=chat_id, text=text, reply_to=None, pending_id=None)
    return _json.dumps({"ok": True, "outgoing_id": out_id})

async def tool_skip_pending(cfg, args: dict) -> str:
    db_mark_pending_skipped(
        cfg.db_path,
        int(args["pending_id"]),
        args.get("reason"),
    )
    return _json.dumps({"ok": True})


# --- Memory handlers ---

async def tool_get_chat_prompt(cfg, args: dict) -> str:
    chat_id = int(args["chat_id"])
    chat = db_get_chat(cfg.db_path, chat_id)
    if chat is None:
        return _json.dumps({"error": f"chat {chat_id} not found"})
    notes = db_list_chat_notes(cfg.db_path, chat_id)
    return _json.dumps({
        "chat_id": chat_id,
        "manual_prompt": chat["manual_prompt"],
        "notes": notes,
    }, default=str)


async def tool_set_chat_prompt(cfg, args: dict) -> str:
    update_manual_prompt(cfg.db_path, int(args["chat_id"]), args["text"])
    return _json.dumps({"ok": True})


async def tool_add_chat_note(cfg, args: dict) -> str:
    note_id = db_add_chat_note(cfg.db_path, int(args["chat_id"]), args["note"])
    return _json.dumps({"ok": True, "note_id": note_id})


async def tool_update_chat_note(cfg, args: dict) -> str:
    db_update_chat_note(cfg.db_path, int(args["note_id"]), args["new_text"])
    return _json.dumps({"ok": True})


async def tool_delete_chat_note(cfg, args: dict) -> str:
    db_delete_chat_note(cfg.db_path, int(args["note_id"]))
    return _json.dumps({"ok": True})


# --- Global control handlers ---

async def tool_pause_all_replies(cfg, args: dict) -> str:
    db_set_setting(cfg.db_path, "replies_paused", "1")
    return _json.dumps({"ok": True, "paused": True})


async def tool_resume_all_replies(cfg, args: dict) -> str:
    db_set_setting(cfg.db_path, "replies_paused", "0")
    return _json.dumps({"ok": True, "paused": False})


async def tool_get_status(cfg, args: dict) -> str:
    with connect(cfg.db_path) as conn:
        active_chats = conn.execute(
            "SELECT COUNT(*) FROM chats WHERE enabled = 1"
        ).fetchone()[0]
        pending_count = conn.execute(
            "SELECT COUNT(*) FROM pending_replies WHERE status = 'pending'"
        ).fetchone()[0]
        outgoing_queued = conn.execute(
            "SELECT COUNT(*) FROM outgoing WHERE status = 'queued'"
        ).fetchone()[0]

    paused = db_get_setting(cfg.db_path, "replies_paused") == "1"

    return _json.dumps({
        "active_chats": active_chats,
        "pending_count": pending_count,
        "outgoing_queued": outgoing_queued,
        "paused": paused,
    })


# --- Tool registry ---

_HANDLERS = {
    "list_active_chats": tool_list_active_chats,
    "add_chat": tool_add_chat,
    "remove_chat": tool_remove_chat,
    "pause_chat": tool_pause_chat,
    "resume_chat": tool_resume_chat,
    "get_pending_messages": tool_get_pending_messages,
    "send_reply": tool_send_reply,
    "send_proactive": tool_send_proactive,
    "skip_pending": tool_skip_pending,
    "get_chat_prompt": tool_get_chat_prompt,
    "set_chat_prompt": tool_set_chat_prompt,
    "add_chat_note": tool_add_chat_note,
    "update_chat_note": tool_update_chat_note,
    "delete_chat_note": tool_delete_chat_note,
    "pause_all_replies": tool_pause_all_replies,
    "resume_all_replies": tool_resume_all_replies,
    "get_status": tool_get_status,
}


@server.list_tools()
async def list_tools() -> list[Tool]:
    return [
        Tool(
            name="list_active_chats",
            description="List chats currently monitored by the Telegram daemon.",
            inputSchema={
                "type": "object",
                "properties": {
                    "include_disabled": {"type": "boolean", "default": False}
                },
            },
        ),
        Tool(
            name="add_chat",
            description="Add a chat to the monitoring list. Requires Telegram chat_id (numeric).",
            inputSchema={
                "type": "object",
                "required": ["chat_id", "title", "type"],
                "properties": {
                    "chat_id": {"type": "integer"},
                    "title": {"type": "string"},
                    "type": {"type": "string", "enum": ["private", "group"]},
                    "manual_prompt": {"type": "string"},
                },
            },
        ),
        Tool(
            name="remove_chat",
            description="Remove a chat from monitoring (cascades notes and messages).",
            inputSchema={
                "type": "object",
                "required": ["chat_id"],
                "properties": {"chat_id": {"type": "integer"}},
            },
        ),
        Tool(
            name="pause_chat",
            description="Temporarily disable a chat without removing it.",
            inputSchema={
                "type": "object",
                "required": ["chat_id"],
                "properties": {"chat_id": {"type": "integer"}},
            },
        ),
        Tool(
            name="resume_chat",
            description="Re-enable a paused chat.",
            inputSchema={
                "type": "object",
                "required": ["chat_id"],
                "properties": {"chat_id": {"type": "integer"}},
            },
        ),
        Tool(
            name="get_pending_messages",
            description=(
                "Get messages awaiting reply. Returns full context: chat metadata, "
                "manual_prompt + learned notes, trigger message, last N messages, "
                "and reply_thread (if trigger was a reply)."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "limit": {"type": "integer", "default": 10, "minimum": 1, "maximum": 50}
                },
            },
        ),
        Tool(
            name="send_reply",
            description="Send a reply to a pending message. Daemon will deliver with anti-ban delay.",
            inputSchema={
                "type": "object",
                "required": ["pending_id", "text"],
                "properties": {
                    "pending_id": {"type": "integer"},
                    "text": {"type": "string"},
                },
            },
        ),
        Tool(
            name="skip_pending",
            description="Mark a pending message as skipped (no reply will be sent).",
            inputSchema={
                "type": "object",
                "required": ["pending_id"],
                "properties": {
                    "pending_id": {"type": "integer"},
                    "reason": {"type": "string"},
                },
            },
        ),
        Tool(
            name="get_chat_prompt",
            description="Get the manual prompt and all learned notes for a chat.",
            inputSchema={
                "type": "object", "required": ["chat_id"],
                "properties": {"chat_id": {"type": "integer"}},
            },
        ),
        Tool(
            name="set_chat_prompt",
            description="Set or replace the manual system prompt for a chat.",
            inputSchema={
                "type": "object", "required": ["chat_id", "text"],
                "properties": {
                    "chat_id": {"type": "integer"},
                    "text": {"type": "string"},
                },
            },
        ),
        Tool(
            name="add_chat_note",
            description=(
                "Add a learned fact about this chat (participants, inside jokes, context). "
                "Use this to remember important things across sessions."
            ),
            inputSchema={
                "type": "object", "required": ["chat_id", "note"],
                "properties": {
                    "chat_id": {"type": "integer"},
                    "note": {"type": "string"},
                },
            },
        ),
        Tool(
            name="update_chat_note",
            description="Update an existing note (use when a fact becomes outdated).",
            inputSchema={
                "type": "object", "required": ["note_id", "new_text"],
                "properties": {
                    "note_id": {"type": "integer"},
                    "new_text": {"type": "string"},
                },
            },
        ),
        Tool(
            name="delete_chat_note",
            description="Delete a note permanently.",
            inputSchema={
                "type": "object", "required": ["note_id"],
                "properties": {"note_id": {"type": "integer"}},
            },
        ),
        Tool(
            name="send_proactive",
            description="Send an unprompted message to a chat (no pending reply needed). Use for proactive outreach.",
            inputSchema={
                "type": "object",
                "required": ["chat_id", "text"],
                "properties": {
                    "chat_id": {"type": "integer"},
                    "text": {"type": "string"},
                },
            },
        ),
        Tool(
            name="pause_all_replies",
            description="Kill switch: stops daemon from sending any queued messages (daemon keeps running).",
            inputSchema={"type": "object", "properties": {}},
        ),
        Tool(
            name="resume_all_replies",
            description="Resume sending queued messages after a pause_all_replies.",
            inputSchema={"type": "object", "properties": {}},
        ),
        Tool(
            name="get_status",
            description="Get counts: active chats, pending replies, queued outgoing, paused flag.",
            inputSchema={"type": "object", "properties": {}},
        ),
    ]


@server.call_tool()
async def call_tool(name: str, arguments: dict[str, Any]) -> list[TextContent]:
    handler = _HANDLERS.get(name)
    if handler is None:
        return [TextContent(type="text", text=_json.dumps({"error": f"Unknown tool: {name}"}))]
    try:
        result = await handler(_cfg, arguments)
        return [TextContent(type="text", text=result)]
    except Exception as e:
        log.exception("Tool %s failed", name)
        return [TextContent(type="text", text=_json.dumps({"error": repr(e)}))]


async def main():
    global _cfg
    _cfg = load_config()
    init_db(_cfg.db_path)
    log.info("MCP server starting (db=%s)", _cfg.db_path)

    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
