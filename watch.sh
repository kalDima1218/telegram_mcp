#!/bin/bash
# Polls pending_replies, processes one at a time. Also sends proactive message every 60s.
DB="/Users/dmitry/typst/telegram_mcp/state.db"
LAST_PROACTIVE=0

echo "Watching for pending Telegram messages..."
while true; do
    COUNT=$(sqlite3 "$DB" "SELECT COUNT(*) FROM pending_replies WHERE status='pending'" 2>/dev/null || echo 0)
    if [ "$COUNT" -gt "0" ]; then
        echo "[$(date +%H:%M:%S)] Found $COUNT pending — processing all..."
        claude --model claude-haiku-4-5-20251001 -p "Используй telegram MCP. Вызови get_pending_messages и для КАЖДОГО сообщения из списка придумай подходящий ответ с учётом контекста и manual_prompt чата, затем вызови send_reply. Обработай все сообщения."
    else
        NOW=$(date +%s)
        if [ $((NOW - LAST_PROACTIVE)) -ge 600 ]; then
            echo "[$(date +%H:%M:%S)] Sending proactive message..."
            claude -p "Используй telegram MCP. Вызови list_active_chats чтобы узнать chat_id и manual_prompt активных чатов. Для каждого активного чата придумай инициативное сообщение, соответствующее роли из manual_prompt и духу переписки, затем вызови send_proactive с этим chat_id и текстом."
            LAST_PROACTIVE=$(date +%s)
        else
            sleep 1
        fi
    fi
done
