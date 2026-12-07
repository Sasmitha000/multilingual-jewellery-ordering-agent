from assistant.notify import format_event, telegram_notifier


def test_format_handoff_and_draft():
    t = format_event({"type": "handoff", "channel": "web", "customer_name": "Nimal", "phone": "0771234567",
                      "reason": "discount", "summary": "wants 30%"}, "http://x/admin")
    assert "Nimal · 0771234567" in t and "discount" in t and t.endswith("Inbox: http://x/admin")
    d = format_event({"type": "draft_order", "channel": "web", "draft_id": "DRAFT-1", "total_lkr": 96240})
    assert "LKR 96,240" in d and "no contact given" in d


def test_notifier_off_without_config(monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    assert telegram_notifier() is None
