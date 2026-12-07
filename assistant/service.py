"""Channel-independent chat service.

Every channel (website widget, WhatsApp, CLI) calls ChatService.handle(channel, user_id, text).
The service keeps one agent per conversation, logs every message, handoff and draft order to
SQLite, and pauses the bot for a conversation once it has been handed to a human. Staff can then
reply from the inbox (staff_reply); the website widget picks those replies up by polling, and
other channels can register an outbound sender (e.g. WhatsApp).

Limits of this version (documented in the README):
- Agent memory lives in this process. A restart starts conversations fresh, but the log in
  SQLite survives.
- One store per server. Multi-store comes later.
"""
import json
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field

from .agent import OrderingAgent
from .catalog import Catalog
from .llm import LLMError
from .tools import ConfirmingToolRunner

import os

SESSION_TTL_S = 6 * 3600          # forget a conversation after 6 hours of silence
# A handoff with no staff activity for this long expires, and the bot answers again.
HANDOFF_IDLE_S = float(os.environ.get("HANDOFF_IDLE_MIN", "120")) * 60
MAX_MESSAGE_CHARS = 1000

PAUSED_ACK = "Thanks, our team has your message and will reply to you here."
ERROR_REPLY = "Sorry, something went wrong on our side. Please try again in a moment."

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY, ts REAL, channel TEXT, user_id TEXT, role TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS handoffs (
  id INTEGER PRIMARY KEY, ts REAL, channel TEXT, user_id TEXT, reason TEXT, summary TEXT,
  status TEXT DEFAULT 'open');
CREATE TABLE IF NOT EXISTS drafts (
  id INTEGER PRIMARY KEY, ts REAL, channel TEXT, user_id TEXT, draft_id TEXT, total_lkr INTEGER, json TEXT);
"""
# Columns added after the first release; added to existing databases on start-up.
MIGRATIONS = [
    "ALTER TABLE handoffs ADD COLUMN customer_name TEXT",
    "ALTER TABLE handoffs ADD COLUMN phone TEXT",
    "ALTER TABLE handoffs ADD COLUMN acked INTEGER DEFAULT 0",
]


@dataclass
class Reply:
    text: str
    handed_off: bool = False
    tool_calls: list = field(default_factory=list)
    last_id: int = 0


class _Session:
    def __init__(self, agent, runner):
        self.agent, self.runner = agent, runner
        self.lock = threading.Lock()
        self.last_seen = time.time()


class ChatService:
    def __init__(self, catalog_path, db_path="data/conversations.db", agent_factory=None, notifier=None):
        self.catalog = Catalog(catalog_path)
        self.agent_factory = agent_factory or (lambda runner: OrderingAgent(runner))
        self.notifier = notifier          # optional callable(dict) for staff alerts
        self.outbound = {}                # channel -> callable(user_id, text) for push channels
        self.sessions = {}
        self._lock = threading.Lock()
        self.db = sqlite3.connect(db_path, check_same_thread=False)
        self.db.executescript(SCHEMA)
        for sql in MIGRATIONS:
            try:
                self.db.execute(sql)
            except sqlite3.OperationalError:
                pass                      # column already exists
        self.db.commit()
        self._db_lock = threading.Lock()

    # ---------- storage ----------
    def _exec(self, sql, args=()):
        with self._db_lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur

    def _log(self, channel, user_id, role, text):
        return self._exec("INSERT INTO messages (ts, channel, user_id, role, text) VALUES (?,?,?,?,?)",
                          (time.time(), channel, user_id, role, text)).lastrowid

    def _open_handoff(self, channel, user_id):
        row = self._exec("SELECT id, acked, ts FROM handoffs WHERE channel=? AND user_id=? AND status='open' "
                         "ORDER BY id DESC LIMIT 1", (channel, user_id)).fetchone()
        if not row:
            return None
        hid, acked, ts = row
        last_staff = self._exec("SELECT MAX(ts) FROM messages WHERE channel=? AND user_id=? AND role='staff'",
                                (channel, user_id)).fetchone()[0] or 0
        if time.time() - max(ts, last_staff) > HANDOFF_IDLE_S:
            self._exec("UPDATE handoffs SET status='expired' WHERE id=?", (hid,))   # nobody picked it up
            return None
        return hid, acked

    def is_paused(self, channel, user_id):
        return self._open_handoff(channel, user_id) is not None

    def take_over(self, channel, user_id, by="staff"):
        """Staff joins a live chat on their own initiative: the bot goes quiet for this customer."""
        if not self.is_paused(channel, user_id):
            self._exec("INSERT INTO handoffs (ts, channel, user_id, reason, summary, acked) VALUES (?,?,?,?,?,1)",
                       (time.time(), channel, user_id, "staff_takeover", f"Taken over by {by}"))

    def recent_conversations(self, limit=20):
        rows = self._exec("SELECT channel, user_id, MAX(id), MAX(ts) FROM messages GROUP BY channel, user_id "
                          "ORDER BY MAX(id) DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for channel, user_id, last_id, ts in rows:
            last = self._exec("SELECT role, text FROM messages WHERE id=?", (last_id,)).fetchone()
            out.append({"channel": channel, "user_id": user_id, "ts": ts, "last_role": last[0],
                        "last_text": last[1][:160], "paused": self.is_paused(channel, user_id)})
        return out

    def resolve_handoff(self, handoff_id):
        """Staff finished with the customer: the bot takes the conversation back."""
        self._exec("UPDATE handoffs SET status='resolved' WHERE id=?", (handoff_id,))

    def list_handoffs(self, status="open"):
        cols = ["id", "ts", "channel", "user_id", "reason", "summary", "status", "customer_name", "phone"]
        rows = self._exec(f"SELECT {', '.join(cols)} FROM handoffs WHERE status=? ORDER BY ts DESC",
                          (status,)).fetchall()
        return [dict(zip(cols, r)) for r in rows]

    def list_drafts(self, limit=50):
        rows = self._exec("SELECT ts, channel, user_id, json FROM drafts ORDER BY ts DESC LIMIT ?",
                          (limit,)).fetchall()
        return [{"ts": ts, "channel": c, "user_id": u, **json.loads(j)} for ts, c, u, j in rows]

    def transcript(self, channel, user_id, after_id=0, roles=None):
        sql = "SELECT id, ts, role, text FROM messages WHERE channel=? AND user_id=? AND id>?"
        args = [channel, user_id, after_id]
        if roles:
            sql += f" AND role IN ({','.join('?' * len(roles))})"
            args += list(roles)
        rows = self._exec(sql + " ORDER BY id", args).fetchall()
        return [{"id": i, "ts": ts, "role": r, "text": t} for i, ts, r, t in rows]

    # ---------- staff ----------
    def staff_reply(self, channel, user_id, text):
        text = (text or "").strip()[:MAX_MESSAGE_CHARS]
        if not text:
            raise ValueError("empty message")
        send = self.outbound.get(channel)
        if send:
            send(user_id, text)           # push channels (WhatsApp); raises if it could not be delivered
        return self._log(channel, user_id, "staff", text)   # the web widget polls for this

    # ---------- sessions ----------
    def _session(self, channel, user_id):
        key, now = f"{channel}:{user_id}", time.time()
        with self._lock:
            for k in [k for k, s in self.sessions.items() if now - s.last_seen > SESSION_TTL_S]:
                del self.sessions[k]
            s = self.sessions.get(key)
            if s is None:
                runner = ConfirmingToolRunner(self.catalog, channel=channel)
                s = self.sessions[key] = _Session(self.agent_factory(runner), runner)
            s.last_seen = now
            return s

    @staticmethod
    def new_user_id():
        return uuid.uuid4().hex

    # ---------- main entry point ----------
    def handle(self, channel: str, user_id: str, text: str, display_name: str = None) -> Reply:
        text = (text or "").strip()[:MAX_MESSAGE_CHARS]
        if not text:
            return Reply("")
        last_id = self._log(channel, user_id, "customer", text)
        handoff = self._open_handoff(channel, user_id)
        if handoff:
            # A human owns this conversation: the bot stays silent, apart from one acknowledgement
            # per handoff so the customer knows the message was received.
            hid, acked = handoff
            if acked:
                return Reply("", handed_off=True, last_id=last_id)
            self._exec("UPDATE handoffs SET acked=1 WHERE id=?", (hid,))
            last_id = self._log(channel, user_id, "bot", PAUSED_ACK)
            self._notify({"type": "customer_waiting", "channel": channel, "user_id": user_id, "text": text})
            return Reply(PAUSED_ACK, handed_off=True, last_id=last_id)

        s = self._session(channel, user_id)
        with s.lock:                                   # one turn at a time per conversation
            mark = s.agent.provider.mark()
            calls_before = len(s.runner.calls)
            handoffs_before = len(s.runner.handoffs)
            try:
                turn = s.agent.reply(text)
            except LLMError as exc:
                print(f"[assistant] AI request failed ({channel}): {exc}", flush=True)
                s.agent.provider.rollback(mark)
                last_id = self._log(channel, user_id, "bot", ERROR_REPLY)
                return Reply(ERROR_REPLY, last_id=last_id)
            new_calls = s.runner.calls[calls_before:]
            new_handoffs = s.runner.handoffs[handoffs_before:]

        for h in new_handoffs:
            if channel == "whatsapp":     # the WhatsApp id is the customer's number
                h = {**h, "phone": h.get("phone") or user_id, "customer_name": h.get("customer_name") or display_name}
            # The handoff reply itself already told the customer, so this handoff counts as acknowledged.
            self._exec("INSERT INTO handoffs (ts, channel, user_id, reason, summary, customer_name, phone, acked) "
                       "VALUES (?,?,?,?,?,?,?,1)", (time.time(), channel, user_id, h.get("reason"),
                                                     h.get("summary"), h.get("customer_name"), h.get("phone")))
            self._notify({"type": "handoff", "channel": channel, "user_id": user_id, **h})
        for c in new_calls:
            out = c["output"]
            if c["name"] == "create_draft_order" and isinstance(out, dict) and out.get("draft_id"):
                self._exec("INSERT INTO drafts (ts, channel, user_id, draft_id, total_lkr, json) "
                           "VALUES (?,?,?,?,?,?)", (time.time(), channel, user_id, out["draft_id"],
                                                    out.get("total_lkr"), json.dumps(out, ensure_ascii=False)))
                self._notify({"type": "draft_order", "channel": channel, "user_id": user_id,
                              "draft_id": out["draft_id"], "total_lkr": out.get("total_lkr"),
                              "customer_name": out.get("customer_name"), "phone": out.get("phone")})
        last_id = self._log(channel, user_id, "bot", turn.text)
        return Reply(turn.text, handed_off=bool(new_handoffs), tool_calls=new_calls, last_id=last_id)

    def _notify(self, event):
        if self.notifier:
            try:
                self.notifier(event)
            except Exception:
                pass  # a failed alert must never break the customer's chat
