# Telegram MCP

Autonomous Telegram replies for your personal account, driven by Claude Code. No separate API costs — uses Claude Code's quota.

## What it does

- Listens to selected Telegram chats (personal and groups) from your personal account
- Triggers on `@mention` or reply to your messages
- Claude Code reads the pending queue, formulates replies with per-chat context (manual prompt + learned notes), and sends them
- Anti-ban: random 2-5s delay per message, 30 msg/min rate limit

## Architecture

Two processes sharing SQLite state:

- `daemon.py` — Telethon client: listens, detects triggers, sends outgoing with delays
- `mcp_server.py` — MCP server: exposes tools to Claude Code

## Setup

### 1. Get Telegram API credentials

Visit https://my.telegram.org, log in, create an app, copy `api_id` and `api_hash`.

### 2. Install

```bash
cd telegram_mcp
pip install -e ".[dev]"
```

### 3. Configure

```bash
cp .env.example .env
# Edit .env: set TG_API_ID and TG_API_HASH
```

### 4. Authenticate (one-time)

```bash
python daemon.py --auth
```

Enter phone number, then the code Telegram sends. Session is saved to `session.session`.

### 5. Register MCP with Claude Code

Add to `~/.claude.json`:

```json
{
  "mcpServers": {
    "telegram": {
      "command": "python",
      "args": ["/absolute/path/to/telegram_mcp/mcp_server.py"]
    }
  }
}
```

Restart Claude Code.

## Running

### Start daemon (leave running)

```bash
python daemon.py
```

Recommended: run under `tmux`, `screen`, or `systemd`/`launchd` for persistence.

### Use from Claude Code

Add a chat to monitor:

```
use telegram MCP to add chat id=<chat_id>, title='My Friend', type=private, manual_prompt='Be casual and friendly'
```

Set a reply loop:

```
/loop проверяй pending сообщения в telegram и отвечай
```

Claude Code will periodically call `get_pending_messages` and respond.

## MCP tools reference

**Chat management:**
- `list_active_chats`
- `add_chat(chat_id, title, type, manual_prompt?)`
- `remove_chat(chat_id)`
- `pause_chat(chat_id)` / `resume_chat(chat_id)`

**Pending queue:**
- `get_pending_messages(limit?)` — returns full context
- `send_reply(pending_id, text)` — enqueue outgoing
- `skip_pending(pending_id, reason?)`

**Memory:**
- `get_chat_prompt(chat_id)`
- `set_chat_prompt(chat_id, text)`
- `add_chat_note(chat_id, note)`
- `update_chat_note(note_id, new_text)`
- `delete_chat_note(note_id)`

**Global control:**
- `pause_all_replies()` / `resume_all_replies()`
- `get_status()`

## Security

- `.env`, `*.session`, `state.db` are in `.gitignore`
- Session file = full Telegram access. Keep it safe, don't sync to cloud drives.
- SQLite DB contains your message history.

## Testing

```bash
pytest -v
```

Unit tests only — daemon and end-to-end flows are verified manually.

## Limitations (MVP)

- Text messages only (no media, no voice)
- No reaction emoji
- No channel support
- Single account per daemon

## Troubleshooting

- **"No user_id in settings"** — run `python daemon.py --auth` first.
- **FloodWait errors** — daemon auto-waits; reduce `RATE_LIMIT_PER_MINUTE` if persistent.
- **MCP tool not found** — restart Claude Code after editing `~/.claude.json`.
- **Daemon not receiving events** — verify chat is added via `list_active_chats`, check `enabled=1`.
