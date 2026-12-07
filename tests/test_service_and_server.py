import json

import pytest

from assistant.agent import OrderingAgent
from assistant.llm import LLMError, LLMStep, ToolCall
from assistant.service import PAUSED_ACK, ChatService
from data.generate_catalog import build_catalog

ORDER = {"items": [{"product_id": "JW-016", "size": "one_size", "quantity": 1}],
         "customer_name": "Test Person", "phone": "0771234567", "delivery_address": "12 Test Road, Kandy"}


class Scripted:
    """Fake provider: returns pre-written steps, no network."""
    def __init__(self, steps):
        self.steps, self.history = list(steps), []

    def mark(self):
        return len(self.history)

    def rollback(self, mark):
        del self.history[mark:]

    def send_user(self, text):
        self.history.append(text)
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return step

    def send_tool_results(self, results):
        return self.steps.pop(0)


def make_service(tmp_path, steps, notifier=None):
    cat = tmp_path / "c.json"
    cat.write_text(json.dumps(build_catalog()), encoding="utf-8")
    return ChatService(cat, tmp_path / "t.db",
                       agent_factory=lambda r: OrderingAgent(r, provider=Scripted(steps)), notifier=notifier)


def test_reply_is_logged(tmp_path):
    svc = make_service(tmp_path, [LLMStep(text="Hello!")])
    assert svc.handle("web", "u1", "hi").text == "Hello!"
    assert [m["role"] for m in svc.transcript("web", "u1")] == ["customer", "bot"]


def test_handoff_pauses_bot_until_resolved(tmp_path):
    events = []
    steps = [LLMStep(tool_calls=[ToolCall("1", "handoff_to_human", {"reason": "discount", "summary": "wants 30%"})]),
             LLMStep(text="I've passed this to our team."), LLMStep(text="Back to the bot.")]
    svc = make_service(tmp_path, steps, notifier=events.append)
    assert svc.handle("cli", "u1", "discount?").handed_off
    assert events[0]["type"] == "handoff"
    paused = svc.handle("cli", "u1", "hello?")
    assert paused.text == "" and paused.handed_off          # handoff reply already told them
    [h] = svc.list_handoffs()
    svc.resolve_handoff(h["id"])
    assert svc.handle("cli", "u1", "hi again").text == "Back to the bot."


def test_conversations_are_separate(tmp_path):
    svc = make_service(tmp_path, [LLMStep(text="a"), LLMStep(text="b")])
    svc.handle("web", "u1", "x")
    svc.handle("web", "u2", "y")
    assert len(svc.sessions) == 2


def test_confirmed_draft_is_stored_and_notified(tmp_path):
    events = []
    steps = [LLMStep(tool_calls=[ToolCall("1", "create_draft_order", ORDER)]), LLMStep(text="Please confirm"),
             LLMStep(tool_calls=[ToolCall("2", "create_draft_order", ORDER)]), LLMStep(text="Done")]
    svc = make_service(tmp_path, steps, notifier=events.append)
    svc.handle("web", "u1", "my details ...")
    assert svc.list_drafts() == []
    svc.handle("web", "u1", "yes confirm")
    [d] = svc.list_drafts()
    assert d["draft_id"].startswith("DRAFT-") and events[-1]["type"] == "draft_order"


def test_api_error_gives_friendly_reply(tmp_path):
    svc = make_service(tmp_path, [LLMError("boom")])
    assert "something went wrong" in svc.handle("web", "u1", "hi").text


# ---------- HTTP layer ----------
@pytest.fixture
def client(tmp_path, monkeypatch):
    fastapi = pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    import server
    monkeypatch.setattr(server, "ADMIN_TOKEN", "secret-token")
    monkeypatch.setattr(server, "RATE_LIMIT_PER_MIN", 3)
    server._hits.clear()
    server._service = make_service(tmp_path, [LLMStep(text=f"reply {i}") for i in range(10)])
    return TestClient(server.app)


def test_chat_endpoint_and_session(client):
    r = client.post("/api/chat", json={"message": "hi"}).json()
    assert r["reply"] == "reply 0" and len(r["session_id"]) == 32
    r2 = client.post("/api/chat", json={"message": "again", "session_id": r["session_id"]}).json()
    assert r2["session_id"] == r["session_id"]


def test_rejects_bad_input_and_rate_limits(client):
    assert client.post("/api/chat", json={"message": ""}).status_code == 422
    assert client.post("/api/chat", json={"message": "x" * 1001}).status_code == 422
    assert client.post("/api/chat", json={"message": "x", "session_id": "../etc"}).status_code == 422
    codes = [client.post("/api/chat", json={"message": "x"}).status_code for _ in range(4)]
    assert codes[-1] == 429


def test_admin_requires_token(client):
    assert client.get("/admin/api/handoffs").status_code == 401
    assert client.get("/admin/api/handoffs", headers={"X-Admin-Token": "wrong"}).status_code == 401
    assert client.get("/admin/api/handoffs", headers={"X-Admin-Token": "secret-token"}).status_code == 200


def test_widget_and_demo_are_served(client):
    assert "jwc-btn" in client.get("/widget.js").text
    assert "widget.js" in client.get("/demo").text


def test_web_handoff_needs_contact_then_records_it(tmp_path):
    events = []
    steps = [LLMStep(tool_calls=[ToolCall("1", "handoff_to_human", {"reason": "discount", "summary": "x"})]),
             LLMStep(text="Can I have your name and number?"),
             LLMStep(tool_calls=[ToolCall("2", "handoff_to_human", {"reason": "discount", "summary": "x",
                                                                     "customer_name": "Nimal", "phone": "077 123 4567"})]),
             LLMStep(text="Passed to the team.")]
    svc = make_service(tmp_path, steps, notifier=events.append)
    r1 = svc.handle("web", "u1", "discount?")
    assert not r1.handed_off and r1.tool_calls[0]["output"]["status"] == "NEED_CONTACT"
    assert svc.handle("web", "u1", "Nimal 0771234567").handed_off
    [h] = svc.list_handoffs()
    assert h["phone"] == "0771234567" and h["customer_name"] == "Nimal"
    assert events[-1]["phone"] == "0771234567"


def test_web_handoff_allowed_when_customer_declines(tmp_path):
    steps = [LLMStep(tool_calls=[ToolCall("1", "handoff_to_human", {"reason": "r", "summary": "s",
                                                                     "customer_declined_contact": True})]),
             LLMStep(text="ok")]
    svc = make_service(tmp_path, steps)
    assert svc.handle("web", "u1", "no number").handed_off


def test_paused_chat_acks_once_after_takeover_and_staff_reply_is_logged(tmp_path):
    sent = []
    svc = make_service(tmp_path, [LLMStep(text="hi")])
    svc.outbound["whatsapp"] = lambda uid, text: sent.append((uid, text))
    svc.handle("whatsapp", "9477", "hello")
    svc.take_over("whatsapp", "9477")
    assert svc.handle("whatsapp", "9477", "anyone?").text == ""     # takeover is pre-acknowledged
    svc.staff_reply("whatsapp", "9477", "Hi, this is Sasmitha")
    assert sent == [("9477", "Hi, this is Sasmitha")]
    roles = [m["role"] for m in svc.transcript("whatsapp", "9477")]
    assert roles == ["customer", "bot", "customer", "staff"]
    assert svc.recent_conversations()[0]["paused"]


def test_customer_gets_one_ack_when_handoff_not_yet_acked(tmp_path):
    svc = make_service(tmp_path, [])
    import time
    svc._exec("INSERT INTO handoffs (ts, channel, user_id, reason, summary) VALUES (?,'web','u9','r','s')",
              (time.time(),))
    assert svc.handle("web", "u9", "hello").text == PAUSED_ACK
    assert svc.handle("web", "u9", "hello again").text == ""


def test_old_database_is_migrated(tmp_path):
    import sqlite3
    db = tmp_path / "t.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE handoffs (id INTEGER PRIMARY KEY, ts REAL, channel TEXT, user_id TEXT, "
                "reason TEXT, summary TEXT, status TEXT DEFAULT 'open')")
    con.commit(); con.close()
    svc = make_service(tmp_path, [])
    assert svc.list_handoffs() == []


def test_staff_reply_reaches_widget_poll(client):
    import server
    sid = client.post("/api/chat", json={"message": "hi"}).json()["session_id"]
    h = {"X-Admin-Token": "secret-token"}
    assert client.post("/admin/api/reply", json={"channel": "web", "user_id": sid, "text": "Hello from the team"},
                       headers=h).status_code == 200
    data = client.get(f"/api/messages?session_id={sid}&after=0").json()
    assert data["paused"] and [m["text"] for m in data["messages"]] == ["Hello from the team"]
    assert client.post("/admin/api/reply", json={"channel": "web", "user_id": sid, "text": "x"}).status_code == 401
    assert client.get("/api/messages?session_id=bad").status_code == 422


def test_idle_handoff_expires_and_bot_answers_again(tmp_path, monkeypatch):
    import assistant.service as service_mod
    svc = make_service(tmp_path, [LLMStep(text="bot is back")])
    svc._exec("INSERT INTO handoffs (ts, channel, user_id, reason, summary, acked) VALUES (?,?,?,?,?,1)",
              (1.0, "web", "u1", "r", "s"))                      # created long ago, no staff reply
    monkeypatch.setattr(service_mod, "HANDOFF_IDLE_S", 60)
    assert svc.handle("web", "u1", "hello?").text == "bot is back"
    assert svc.list_handoffs("expired")


def test_history_endpoint(client):
    sid = client.post("/api/chat", json={"message": "hi"}).json()["session_id"]
    data = client.get(f"/api/history?session_id={sid}").json()
    assert [m["role"] for m in data["messages"]] == ["customer", "bot"] and data["paused"] is False


def test_daily_cap_and_root_redirect(client, monkeypatch):
    import server
    monkeypatch.setattr(server, "DAILY_MESSAGE_CAP", 1)
    monkeypatch.setattr(server, "RATE_LIMIT_PER_MIN", 100)
    server._daily.update(day="", count=0)
    assert client.post("/api/chat", json={"message": "hi"}).json()["reply"] == "reply 0"
    assert "daily message limit" in client.post("/api/chat", json={"message": "again"}).json()["reply"]
    r = client.get("/", follow_redirects=False)
    assert r.status_code in (302, 307) and r.headers["location"] == "/demo"


def test_trust_proxy_uses_forwarded_ip(client, monkeypatch):
    import server
    monkeypatch.setattr(server, "TRUST_PROXY", True)
    monkeypatch.setattr(server, "RATE_LIMIT_PER_MIN", 1)
    server._hits.clear()
    a = {"x-forwarded-for": "1.1.1.1, 10.0.0.1"}
    b = {"x-forwarded-for": "2.2.2.2"}
    assert client.post("/api/chat", json={"message": "x"}, headers=a).status_code == 200
    assert client.post("/api/chat", json={"message": "x"}, headers=b).status_code == 200   # different visitor
    assert client.post("/api/chat", json={"message": "x"}, headers=a).status_code == 429
