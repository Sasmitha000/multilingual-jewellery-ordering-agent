import hashlib
import hmac
import json

import pytest

from integrations.whatsapp import (SeenIds, WhatsAppClient, WhatsAppError, parse_messages, split_message,
                                   verify_signature)

PAYLOAD = {"object": "whatsapp_business_account", "entry": [{"changes": [{"value": {
    "contacts": [{"wa_id": "94771234567", "profile": {"name": "Nimal"}}],
    "messages": [{"id": "wamid.1", "from": "94771234567", "type": "text", "text": {"body": "ruby ring ekak oni"}},
                 {"id": "wamid.2", "from": "94771234567", "type": "image", "image": {}}]}}]}]}
STATUS_ONLY = {"entry": [{"changes": [{"value": {"statuses": [{"id": "wamid.1", "status": "read"}]}}]}]}


def sign(body: bytes, secret="appsecret"):
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def test_signature_check():
    body = b'{"a":1}'
    assert verify_signature("appsecret", body, sign(body))
    assert not verify_signature("appsecret", body, sign(body, "other"))
    assert not verify_signature("", body, sign(body))
    assert not verify_signature("appsecret", body, "")


def test_parse_text_image_and_status():
    msgs = parse_messages(PAYLOAD)
    assert msgs[0] == {"id": "wamid.1", "from": "94771234567", "type": "text",
                       "text": "ruby ring ekak oni", "name": "Nimal"}
    assert msgs[1]["text"] is None
    assert parse_messages(STATUS_ONLY) == []


def test_split_long_messages_and_dedupe():
    parts = split_message("line\n" * 2000, limit=4096)
    assert all(len(p) <= 4096 for p in parts) and len(parts) == 3
    seen = SeenIds(size=2)
    assert seen.add("a") and not seen.add("a") and seen.add("b") and seen.add("c") and seen.add("a")


class FakeSession:
    def __init__(self, code=200, body=None):
        self.code, self.body, self.sent = code, body or {"messages": [{"id": "x"}]}, []

    def post(self, url, json, headers, timeout):
        self.sent.append((url, json, headers))
        sess = self

        class R:
            status_code = sess.code

            def json(self_inner):
                return sess.body
        return R()


def test_send_text_and_error():
    s = FakeSession()
    WhatsAppClient("tok", "123", "v23.0", session=s).send_text("9477", "hello")
    url, body, headers = s.sent[0]
    assert url.endswith("/v23.0/123/messages") and body["to"] == "9477" and body["text"]["body"] == "hello"
    assert headers["Authorization"] == "Bearer tok"
    bad = FakeSession(400, {"error": {"code": 131047, "message": "Re-engagement message"}})
    with pytest.raises(WhatsAppError, match="131047"):
        WhatsAppClient("tok", "123", session=bad).send_text("9477", "hi")


# ---------- webhook end to end (fake model, fake Meta) ----------
@pytest.fixture
def wa(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    import server
    from assistant.llm import LLMStep, ToolCall
    from tests.test_service_and_server import make_service
    monkeypatch.setenv("WHATSAPP_VERIFY_TOKEN", "verify-me")
    monkeypatch.setenv("WHATSAPP_APP_SECRET", "appsecret")
    monkeypatch.setenv("WHATSAPP_TOKEN", "tok")
    monkeypatch.setenv("WHATSAPP_PHONE_NUMBER_ID", "123")
    fake = FakeSession()
    import integrations.whatsapp as w
    real = w.client_from_env
    monkeypatch.setattr(w, "client_from_env", lambda session=None: real(session=fake))
    server._seen = w.SeenIds()
    steps = [LLMStep(text="Ow, ruby ring thiyenawa."),
             LLMStep(tool_calls=[ToolCall("1", "handoff_to_human", {"reason": "discount", "summary": "s"})]),
             LLMStep(text="Team ekata kiyanawa.")]
    server._service = make_service(tmp_path, steps)
    return TestClient(server.app), fake, server


def test_verify_handshake(wa):
    client, _, _ = wa
    ok = client.get("/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=verify-me&hub.challenge=42")
    assert ok.status_code == 200 and ok.text == "42"
    assert client.get("/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=no&hub.challenge=42").status_code == 403


def test_webhook_replies_and_rejects_unsigned(wa):
    client, fake, _ = wa
    body = json.dumps(PAYLOAD).encode()
    assert client.post("/webhooks/whatsapp", content=body).status_code == 401
    r = client.post("/webhooks/whatsapp", content=body, headers={"x-hub-signature-256": sign(body),
                                                                  "content-type": "application/json"})
    assert r.status_code == 200
    texts = [b["text"]["body"] for _, b, _ in fake.sent if b.get("type") == "text"]
    assert texts == ["Ow, ruby ring thiyenawa.", "Sorry, I can only read text messages for now. Please type your "
                     "question, and our team will help with photos or voice notes."]
    # Meta retries the same webhook: no second reply
    client.post("/webhooks/whatsapp", content=body, headers={"x-hub-signature-256": sign(body)})
    assert len([b for _, b, _ in fake.sent if b.get("type") == "text"]) == 2


def test_whatsapp_handoff_uses_number_and_staff_reply_goes_out(wa):
    client, fake, server = wa
    server.ADMIN_TOKEN = "secret-token"
    svc = server.service()
    svc.outbound["whatsapp"] = lambda uid, text: fake.sent.append(("staff", {"to": uid, "text": text}, {}))
    svc.handle("whatsapp", "94771234567", "first")
    svc.handle("whatsapp", "94771234567", "discount please", display_name="Nimal")
    [h] = svc.list_handoffs()
    assert h["phone"] == "94771234567" and h["customer_name"] == "Nimal"
    r = client.post("/admin/api/reply", json={"channel": "whatsapp", "user_id": "94771234567", "text": "Hi Nimal"},
                    headers={"X-Admin-Token": "secret-token"})
    assert r.status_code == 200 and fake.sent[-1][1] == {"to": "94771234567", "text": "Hi Nimal"}
