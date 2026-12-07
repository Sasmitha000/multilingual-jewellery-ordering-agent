"""WhatsApp Cloud API channel (Meta). Same ChatService as the website, different pipe.

Flow: customer messages the store's WhatsApp number -> Meta POSTs a webhook to /webhooks/whatsapp
-> we check Meta's signature, answer 200 straight away, run the agent in the background, and send
the reply with the Graph API. Staff replies from the inbox go out the same way.

.env (WhatsApp > API Setup in your Meta app; App secret is under App settings > Basic):
  WHATSAPP_TOKEN=...              access token (the test one expires in ~24h)
  WHATSAPP_PHONE_NUMBER_ID=...    the "Phone number ID", not the phone number itself
  WHATSAPP_VERIFY_TOKEN=...       any random string; paste the same one into Meta's webhook form
  WHATSAPP_APP_SECRET=...         used to verify that webhooks really come from Meta
  WHATSAPP_GRAPH_VERSION=v23.0    match the version in the sample request on the API Setup page

WhatsApp rule to remember: free-form replies (bot or staff) can only be sent within 24 hours of the
customer's last message. Outside that window Meta requires a pre-approved template.
"""
import hashlib
import hmac
import os
from collections import OrderedDict

MAX_WHATSAPP_CHARS = 4096
UNSUPPORTED_REPLY = ("Sorry, I can only read text messages for now. Please type your question, "
                     "and our team will help with photos or voice notes.")


class WhatsAppError(Exception):
    pass


def verify_signature(app_secret: str, raw_body: bytes, header: str) -> bool:
    """Meta signs each webhook with HMAC-SHA256 of the raw body using the app secret."""
    if not app_secret or not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.split("=", 1)[1])


def parse_messages(payload: dict) -> list:
    """Pull incoming customer messages out of a webhook payload. Status updates are ignored."""
    out = []
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            names = {c.get("wa_id"): (c.get("profile") or {}).get("name") for c in value.get("contacts") or []}
            for m in value.get("messages") or []:
                kind = m.get("type")
                text = None
                if kind == "text":
                    text = (m.get("text") or {}).get("body")
                elif kind == "button":
                    text = (m.get("button") or {}).get("text")
                elif kind == "interactive":
                    i = m.get("interactive") or {}
                    text = (i.get("button_reply") or i.get("list_reply") or {}).get("title")
                out.append({"id": m.get("id"), "from": m.get("from"), "type": kind,
                            "text": text, "name": names.get(m.get("from"))})
    return out


def split_message(text: str, limit: int = MAX_WHATSAPP_CHARS) -> list:
    parts, text = [], text.strip()
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        cut = cut if cut > limit // 2 else limit
        parts.append(text[:cut].strip())
        text = text[cut:].strip()
    return parts + ([text] if text else [])


class SeenIds:
    """Meta can deliver the same webhook more than once; remember recent message ids."""
    def __init__(self, size=2000):
        self.size, self.ids = size, OrderedDict()

    def add(self, msg_id) -> bool:
        """True if new, False if already seen."""
        if not msg_id or msg_id in self.ids:
            return False
        self.ids[msg_id] = True
        if len(self.ids) > self.size:
            self.ids.popitem(last=False)
        return True


class WhatsAppClient:
    def __init__(self, token, phone_number_id, version="v23.0", session=None):
        if session is None:
            import requests
            session = requests.Session()
        self.url = f"https://graph.facebook.com/{version}/{phone_number_id}/messages"
        self.headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        self.s = session

    def _post(self, body):
        r = self.s.post(self.url, json=body, headers=self.headers, timeout=20)
        if r.status_code >= 400:
            try:
                err = r.json().get("error", {})
                msg = f"{err.get('code')}: {err.get('message')}"
            except Exception:
                msg = f"HTTP {r.status_code}"
            raise WhatsAppError(msg)
        return r.json()

    def send_text(self, to: str, text: str):
        for part in split_message(text):
            self._post({"messaging_product": "whatsapp", "recipient_type": "individual", "to": to,
                        "type": "text", "text": {"preview_url": False, "body": part}})

    def mark_read(self, message_id: str):
        try:
            self._post({"messaging_product": "whatsapp", "status": "read", "message_id": message_id})
        except Exception:
            pass  # cosmetic only


def client_from_env(session=None):
    token, pnid = os.environ.get("WHATSAPP_TOKEN"), os.environ.get("WHATSAPP_PHONE_NUMBER_ID")
    if not token or not pnid:
        return None
    return WhatsAppClient(token, pnid, os.environ.get("WHATSAPP_GRAPH_VERSION", "v23.0"), session)
