"""Staff alerts. Free option: a Telegram bot message to the shop owner's phone.

Set in .env:
  TELEGRAM_BOT_TOKEN=...   from @BotFather
  TELEGRAM_CHAT_ID=...     your chat id (message your bot once, then open
                           https://api.telegram.org/bot<TOKEN>/getUpdates and copy "chat":{"id": ...})
  ADMIN_URL=http://127.0.0.1:8000/admin   (optional, added to each alert)
Alerts are sent in a background thread, so a slow Telegram never slows the customer's chat.
"""
import os
import threading


def format_event(e: dict, admin_url: str = "") -> str:
    who = " · ".join(x for x in (e.get("customer_name"), e.get("phone")) if x) or "no contact given"
    if e["type"] == "handoff":
        text = f"🔔 Customer needs a person ({e.get('channel')})\n{who}\nReason: {e.get('reason') or '-'}"
        if e.get("summary"):
            text += f"\n{e['summary']}"
    elif e["type"] == "draft_order":
        total = e.get("total_lkr")
        text = f"🧾 New draft order {e.get('draft_id')} ({e.get('channel')})\n{who}"
        if isinstance(total, int):
            text += f"\nTotal: LKR {total:,}"
    elif e["type"] == "customer_waiting":
        text = f"💬 Customer wrote again while waiting ({e.get('channel')}):\n{(e.get('text') or '')[:300]}"
    else:
        text = f"Event: {e.get('type')}"
    return text + (f"\nInbox: {admin_url}" if admin_url else "")


def telegram_notifier(session=None):
    """Return a notifier callable, or None when Telegram is not configured."""
    token, chat_id = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        return None
    admin_url = os.environ.get("ADMIN_URL", "")
    if session is None:
        import requests
        session = requests

    def send(event):
        def _post():
            try:
                session.post(f"https://api.telegram.org/bot{token}/sendMessage",
                             json={"chat_id": chat_id, "text": format_event(event, admin_url)}, timeout=10)
            except Exception:
                pass
        threading.Thread(target=_post, daemon=True).start()

    return send
