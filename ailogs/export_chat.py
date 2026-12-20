"""Pull one conversation out of a Claude data export and write it as Markdown.

The export (Settings > Privacy > Export data) contains ALL your chats, so only the one
matching --title is written here; don't commit the full export.

Usage: python ai-logs/export_chat.py path/to/conversations.json --title "Take-home"
"""
import argparse
import json
from pathlib import Path


def text_of(message):
    if message.get("text"):
        return message["text"]
    parts = [c.get("text", "") for c in message.get("content", []) if c.get("type") == "text"]
    return "\n\n".join(p for p in parts if p)


parser = argparse.ArgumentParser()
parser.add_argument("export")
parser.add_argument("--title", required=True, help="part of the chat's title")
args = parser.parse_args()

chats = [c for c in json.loads(Path(args.export).read_text())
         if args.title.lower() in (c.get("name") or "").lower()]
if len(chats) != 1:
    raise SystemExit(f"{len(chats)} chats match {args.title!r}: {[c.get('name') for c in chats]}")
chat = chats[0]

out = Path(__file__).parent
(out / "claude-chat.json").write_text(json.dumps(chat, indent=2, ensure_ascii=False))
lines = [f"# {chat.get('name')}", "", f"Exported from Claude; started {chat.get('created_at')}.", ""]
for m in chat.get("chat_messages", []):
    who = "**Me**" if m.get("sender") == "human" else "**Claude**"
    lines += [f"### {who}  ", f"_{m.get('created_at', '')}_", "", text_of(m), ""]
(out / "claude-chat.md").write_text("\n".join(lines))
print(f"wrote ai-logs/claude-chat.md and claude-chat.json ({len(chat.get('chat_messages', []))} messages)")
