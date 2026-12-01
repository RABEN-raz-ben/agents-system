"""Small durable extracts of older conversation turns with transcript provenance."""

import re

from .knowledge import clip
from .store import decoded, now, packed

_RECENT = 12
_MAX_EXCERPTS = 8
_MAX_SCAN = 160
_EXACT = re.compile(r"\b(?:decid\w*|must|constraint\w*|requir\w*|error|pending|blocked|would|resume)\b"
                    r"|החלט|דריש|צריך|חייב|מגבל|תקלה|נשאר", re.IGNORECASE)


def compact(store, conversation, run_id):
    """Compact only messages preceding the target turn, including on late resume."""
    with store._write():
        recent = store._db.execute("""
            SELECT id FROM conversation_messages WHERE conversation=?
              AND id<(SELECT id FROM conversation_messages WHERE conversation=? AND run_id=? AND role='user')
            ORDER BY id DESC LIMIT ?
        """, (conversation, conversation, run_id, _RECENT)).fetchall()
        if len(recent) < _RECENT:
            return None
        cutoff = recent[-1]["id"]
        row = store._db.execute("SELECT cursor,excerpts FROM conversation_compactions WHERE conversation=?",
                                (conversation,)).fetchone()
        previous = decoded(row, "excerpts") if row else {"cursor": 0, "excerpts": []}
        if previous["cursor"] >= cutoff:
            if previous["cursor"] == cutoff:
                return {"before_message": cutoff, "excerpts": previous["excerpts"]}
            previous = {"cursor": 0, "excerpts": []}
        newer = store._db.execute("""
            SELECT id,role,substr(content,1,1600) AS content FROM conversation_messages
             WHERE conversation=? AND id>=? AND id<? ORDER BY id DESC LIMIT ?
        """, (conversation, previous["cursor"], cutoff, _MAX_SCAN))
        merged = {item["message_id"]: item for item in previous["excerpts"]}
        for row in newer:
            content = " ".join(row["content"].split())
            content = "".join(char for char in content if ord(char) >= 32)
            match = _EXACT.search(content)
            start = 0 if match is None else max(0, match.start() - 32)
            excerpt = clip(content[start:], 220)
            merged[row["id"]] = {"message_id": row["id"], "role": row["role"], "text": excerpt,
                                 "priority": int(row["role"] == "user") + 2 * int(match is not None)}
        if not merged:
            return None
        # Retain a few recent turns plus notable earlier statements. Excerpts remain ordered by message ID.
        candidates = sorted(merged.values(), key=lambda item: (-item["priority"], -item["message_id"]))
        recent_ids = set(sorted(merged, reverse=True)[:2])
        chosen = [merged[key] for key in recent_ids]
        chosen.extend([item for item in candidates if item["message_id"] not in recent_ids][:_MAX_EXCERPTS-len(chosen)])
        chosen.sort(key=lambda item: item["message_id"])
        store._db.execute("""
            INSERT INTO conversation_compactions VALUES(?,?,?,?) ON CONFLICT(conversation) DO UPDATE
            SET cursor=excluded.cursor,excerpts=excluded.excerpts,updated_at=excluded.updated_at
            WHERE excluded.cursor>conversation_compactions.cursor
        """, (conversation, cutoff, packed(chosen, 8192), now()))
        return {"before_message": cutoff, "excerpts": chosen}
