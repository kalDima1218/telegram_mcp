"""Telegram daemon: listens to events, detects triggers, sends queued replies.

Run modes:
  python daemon.py --auth    # one-time authentication (interactive)
  python daemon.py           # run event loop + outgoing worker
"""
import argparse
import asyncio
import logging
import random
import sys

from telethon import TelegramClient, events

from config import load_config
from db import (
    init_db, set_setting, get_setting,
    list_chats, insert_message, get_message, update_message_text,
    enqueue_pending, mark_pending_skipped,
    get_next_outgoing, mark_outgoing_sent, mark_outgoing_failed,
    mark_pending_done,
)
from rate_limit import RateLimiter
from triggers import is_mention_of_user, is_reply_to_user


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
log = logging.getLogger("daemon")


async def authenticate(cfg) -> None:
    """Interactive auth: phone -> code -> 2FA (if enabled). Saves session file."""
    client = TelegramClient(cfg.session_path, cfg.api_id, cfg.api_hash)
    await client.start()
    me = await client.get_me()
    log.info("Authenticated as %s (id=%s, username=%s)", me.first_name, me.id, me.username)

    init_db(cfg.db_path)
    set_setting(cfg.db_path, "user_id", str(me.id))
    set_setting(cfg.db_path, "username", me.username or "")
    await client.disconnect()
    log.info("Session saved. You can now run: python daemon.py")


async def _get_active_chat_ids(cfg) -> set[int]:
    return {c["chat_id"] for c in list_chats(cfg.db_path)}


async def _handle_new_message(event, cfg, my_user_id: int, my_username: str) -> None:
    """Persist incoming message; if trigger matches, enqueue pending reply."""
    msg = event.message
    chat_id = event.chat_id

    active_ids = await _get_active_chat_ids(cfg)
    if chat_id not in active_ids:
        return

    if msg.sender_id == my_user_id:
        return

    sender = await event.get_sender()
    sender_name = getattr(sender, "first_name", None) or getattr(sender, "title", None) or "unknown"

    reply_to_id = msg.reply_to.reply_to_msg_id if msg.reply_to else None

    insert_message(
        cfg.db_path,
        chat_id=chat_id,
        message_id=msg.id,
        sender_id=msg.sender_id,
        sender_name=sender_name,
        text=msg.text or "",
        reply_to=reply_to_id,
    )

    entities = msg.entities or []
    if is_mention_of_user(msg.text, entities, my_username, my_user_id):
        enqueue_pending(cfg.db_path, chat_id, msg.id, "mention")
        log.info("Enqueued pending [mention] chat=%s msg=%s", chat_id, msg.id)
        return

    if reply_to_id:
        replied = get_message(cfg.db_path, chat_id, reply_to_id)
        if replied is not None:
            replied_sender_id = replied["sender_id"]
        else:
            # Message not in DB (sent before daemon started) — fetch from Telegram
            try:
                tg_msg = await event.client.get_messages(chat_id, ids=reply_to_id)
                if tg_msg:
                    replied_sender_id = tg_msg.sender_id
                    insert_message(
                        cfg.db_path,
                        chat_id=chat_id,
                        message_id=tg_msg.id,
                        sender_id=tg_msg.sender_id,
                        sender_name=None,
                        text=tg_msg.text or "",
                        reply_to=tg_msg.reply_to.reply_to_msg_id if tg_msg.reply_to else None,
                    )
                else:
                    replied_sender_id = None
            except Exception as e:
                log.warning("Could not fetch replied message %s: %s", reply_to_id, e)
                replied_sender_id = None

        if is_reply_to_user(replied_sender_id, my_user_id):
            enqueue_pending(cfg.db_path, chat_id, msg.id, "reply")
            log.info("Enqueued pending [reply] chat=%s msg=%s", chat_id, msg.id)


async def _outgoing_worker(client: TelegramClient, cfg) -> None:
    """Poll outgoing table, send queued messages with delay + rate limit."""
    limiter = RateLimiter(max_per_minute=cfg.rate_limit_per_minute)

    while True:
        row = get_next_outgoing(cfg.db_path)
        if row is None:
            await asyncio.sleep(1.0)
            continue

        if get_setting(cfg.db_path, "replies_paused") == "1":
            await asyncio.sleep(1.0)
            continue

        if not limiter.try_acquire():
            wait = limiter.wait_seconds()
            log.info("Rate limit reached, sleeping %.1fs", wait)
            await asyncio.sleep(wait + 0.1)
            continue

        delay = random.uniform(cfg.min_delay_seconds, cfg.max_delay_seconds)
        await asyncio.sleep(delay)

        try:
            await client.send_message(
                entity=row["chat_id"],
                message=row["text"],
                reply_to=row["reply_to"],
            )
            mark_outgoing_sent(cfg.db_path, row["id"])
            if row["pending_id"]:
                mark_pending_done(cfg.db_path, row["pending_id"])
            log.info("Sent outgoing id=%s chat=%s", row["id"], row["chat_id"])
        except Exception as e:
            from telethon.errors import FloodWaitError
            if isinstance(e, FloodWaitError):
                log.warning("FloodWait: waiting %s seconds", e.seconds)
                await asyncio.sleep(e.seconds + 1)
            else:
                mark_outgoing_failed(cfg.db_path, row["id"], repr(e))
                log.exception("Failed to send outgoing id=%s", row["id"])


async def run_daemon(cfg) -> None:
    init_db(cfg.db_path)
    user_id_str = get_setting(cfg.db_path, "user_id")
    username = get_setting(cfg.db_path, "username", default="")
    if not user_id_str:
        log.error("No user_id in settings. Run: python daemon.py --auth")
        sys.exit(1)
    my_user_id = int(user_id_str)

    client = TelegramClient(cfg.session_path, cfg.api_id, cfg.api_hash)
    await client.start()
    log.info("Daemon started for user_id=%s username=%s", my_user_id, username)

    @client.on(events.NewMessage())
    async def on_new(event):
        try:
            await _handle_new_message(event, cfg, my_user_id, username)
        except Exception as e:
            log.exception("Error handling NewMessage: %s", e)

    @client.on(events.MessageEdited())
    async def on_edited(event):
        try:
            msg = event.message
            if event.chat_id not in await _get_active_chat_ids(cfg):
                return
            update_message_text(cfg.db_path, event.chat_id, msg.id, msg.text or "")
            log.info("Updated edited message chat=%s msg=%s", event.chat_id, msg.id)
        except Exception as e:
            log.exception("Error in MessageEdited: %s", e)

    @client.on(events.MessageDeleted())
    async def on_deleted(event):
        try:
            chat_id = event.chat_id
            for msg_id in event.deleted_ids:
                from db import connect
                with connect(cfg.db_path) as conn:
                    row = conn.execute(
                        """
                        SELECT id FROM pending_replies
                        WHERE chat_id = ? AND message_id = ? AND status = 'pending'
                        """,
                        (chat_id, msg_id) if chat_id else (None, msg_id),
                    ).fetchone()
                    if row:
                        mark_pending_skipped(cfg.db_path, row["id"], "source message deleted")
                        log.info("Marked pending skipped: deleted msg=%s", msg_id)
        except Exception as e:
            log.exception("Error in MessageDeleted: %s", e)

    worker_task = asyncio.create_task(_outgoing_worker(client, cfg))
    try:
        await client.run_until_disconnected()
    finally:
        worker_task.cancel()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--auth", action="store_true", help="Run one-time authentication")
    args = parser.parse_args()

    cfg = load_config()

    if args.auth:
        asyncio.run(authenticate(cfg))
        return

    asyncio.run(run_daemon(cfg))


if __name__ == "__main__":
    main()
