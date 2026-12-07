"""HTTP server: website chat widget API + staff inbox.

Run locally:   uvicorn server:app --port 8000
Then open:     http://127.0.0.1:8000/demo      (a fake store page with the chat bubble)
               http://127.0.0.1:8000/admin     (staff inbox, needs ADMIN_TOKEN)

Add to any client website (WordPress: a "Custom HTML" block or footer script):
  <script src="https://YOUR-SERVER/widget.js" data-store-name="Store Name" defer></script>
"""
import hmac
import json
import os
import time
from collections import defaultdict, deque
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse
from pydantic import BaseModel, Field

from assistant.config import settings
from assistant.notify import telegram_notifier
from assistant.service import MAX_MESSAGE_CHARS, ChatService
from integrations import whatsapp

WEB = Path(__file__).parent / "web"
RATE_LIMIT_PER_MIN = int(os.environ.get("RATE_LIMIT_PER_MIN", "20"))
# Public demo protection: total customer messages per UTC day (0 = unlimited) and whether to trust
# the hosting platform's X-Forwarded-For header for the visitor's IP (set TRUST_PROXY=1 on Render).
DAILY_MESSAGE_CAP = int(os.environ.get("DAILY_MESSAGE_CAP", "0"))
TRUST_PROXY = os.environ.get("TRUST_PROXY", "0") == "1"
DEMO_LIMIT_REPLY = ("This public demo has reached its daily message limit (it runs on a free AI quota). "
                    "Please try again tomorrow, or run it locally from the GitHub repo.")
ADMIN_TOKEN = os.environ.get("ADMIN_TOKEN", "")
ALLOWED_ORIGINS = [o.strip() for o in os.environ.get("ALLOWED_ORIGINS", "*").split(",") if o.strip()]

app = FastAPI(title="Jewellery ordering assistant", docs_url=None, redoc_url=None)
app.add_middleware(CORSMiddleware, allow_origins=ALLOWED_ORIGINS, allow_methods=["GET", "POST"],
                   allow_headers=["Content-Type", "X-Admin-Token"])

_service = None


def service() -> ChatService:
    global _service
    if _service is None:
        _service = ChatService(settings.catalog_path, os.environ.get("DB_PATH", "data/conversations.db"),
                               notifier=telegram_notifier())
        wa = whatsapp.client_from_env()
        if wa:
            _service.outbound["whatsapp"] = wa.send_text   # staff replies from the inbox go out on WhatsApp
    return _service


# ---------- simple per-IP rate limit (protects your free API quota from abuse) ----------
_hits = defaultdict(deque)
_daily = {"day": "", "count": 0}


def _client_ip(request: Request) -> str:
    if TRUST_PROXY:
        fwd = request.headers.get("x-forwarded-for", "")
        if fwd:
            return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _daily_cap_reached() -> bool:
    if DAILY_MESSAGE_CAP <= 0:
        return False
    today = time.strftime("%Y-%m-%d", time.gmtime())
    if _daily["day"] != today:
        _daily.update(day=today, count=0)
    if _daily["count"] >= DAILY_MESSAGE_CAP:
        return True
    _daily["count"] += 1
    return False


def _rate_limit(ip):
    now, q = time.time(), _hits[ip]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= RATE_LIMIT_PER_MIN:
        raise HTTPException(429, "Too many messages. Please wait a minute.")
    q.append(now)


# ---------- public API ----------
class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)
    session_id: str | None = Field(default=None, max_length=64, pattern=r"^[a-f0-9]{32}$")


@app.get("/health")
def health():
    return {"ok": True, "provider": settings.provider, "model": settings.model}


@app.post("/api/chat")
def chat(body: ChatIn, request: Request):
    _rate_limit(_client_ip(request))
    sid = body.session_id or ChatService.new_user_id()
    if _daily_cap_reached():
        return {"session_id": sid, "reply": DEMO_LIMIT_REPLY, "handed_off": False, "last_id": 0}
    r = service().handle("web", sid, body.message)
    return {"session_id": sid, "reply": r.text, "handed_off": r.handed_off, "last_id": r.last_id}


@app.get("/api/history")
def history(session_id: str = Query(pattern=r"^[a-f0-9]{32}$")):
    """Lets the widget show the earlier conversation after a page reload."""
    msgs = service().transcript("web", session_id)[-40:]
    return {"messages": [{"id": m["id"], "role": m["role"], "text": m["text"]} for m in msgs],
            "paused": service().is_paused("web", session_id)}


@app.get("/api/messages")
def new_staff_messages(session_id: str = Query(pattern=r"^[a-f0-9]{32}$"), after: int = 0):
    """The widget polls this while a person from the team is handling the chat."""
    msgs = service().transcript("web", session_id, after_id=after, roles=("staff",))
    return {"messages": [{"id": m["id"], "text": m["text"]} for m in msgs],
            "paused": service().is_paused("web", session_id)}


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/demo")


@app.get("/widget.js")
def widget_js():
    return FileResponse(WEB / "widget.js", media_type="application/javascript")


@app.get("/demo", response_class=HTMLResponse)
def demo():
    return FileResponse(WEB / "demo.html")


# ---------- staff inbox ----------
def _check_admin(token):
    if not ADMIN_TOKEN:
        raise HTTPException(503, "Set ADMIN_TOKEN in .env to enable the staff inbox.")
    if not token or not hmac.compare_digest(token, ADMIN_TOKEN):
        raise HTTPException(401, "Wrong admin token.")


@app.get("/admin", response_class=HTMLResponse)
def admin_page():
    return FileResponse(WEB / "admin.html")


@app.get("/admin/api/handoffs")
def admin_handoffs(status: str = "open", x_admin_token: str = Header(default="")):
    _check_admin(x_admin_token)
    out = service().list_handoffs(status)
    for h in out:
        h["transcript"] = service().transcript(h["channel"], h["user_id"])[-20:]
    return out


@app.post("/admin/api/handoffs/{handoff_id}/resolve")
def admin_resolve(handoff_id: int, x_admin_token: str = Header(default="")):
    _check_admin(x_admin_token)
    service().resolve_handoff(handoff_id)
    return {"ok": True}


class StaffMessage(BaseModel):
    channel: str = Field(pattern=r"^[a-z]{2,20}$")
    user_id: str = Field(min_length=1, max_length=64)
    text: str = Field(default="", max_length=MAX_MESSAGE_CHARS)


@app.post("/admin/api/reply")
def admin_reply(body: StaffMessage, x_admin_token: str = Header(default="")):
    _check_admin(x_admin_token)
    if not body.text.strip():
        raise HTTPException(422, "Empty message")
    service().take_over(body.channel, body.user_id)       # replying means the bot stays quiet
    try:
        msg_id = service().staff_reply(body.channel, body.user_id, body.text)
    except whatsapp.WhatsAppError as exc:
        # Most common cause: more than 24 hours since the customer's last message.
        raise HTTPException(502, f"WhatsApp did not accept the message ({exc}). "
                                 "If the customer last wrote over 24 hours ago, call them instead.")
    return {"ok": True, "id": msg_id}


@app.post("/admin/api/takeover")
def admin_takeover(body: StaffMessage, x_admin_token: str = Header(default="")):
    _check_admin(x_admin_token)
    service().take_over(body.channel, body.user_id)
    return {"ok": True}


@app.get("/admin/api/conversations")
def admin_conversations(x_admin_token: str = Header(default="")):
    _check_admin(x_admin_token)
    return service().recent_conversations()


@app.get("/admin/api/drafts")
def admin_drafts(x_admin_token: str = Header(default="")):
    _check_admin(x_admin_token)
    return service().list_drafts()


# ---------- WhatsApp Cloud API webhook ----------
_seen = whatsapp.SeenIds()


@app.get("/webhooks/whatsapp")
def whatsapp_verify(request: Request):
    """Meta calls this once when you save the webhook URL, to check you own it."""
    q = request.query_params
    expected = os.environ.get("WHATSAPP_VERIFY_TOKEN", "")
    if q.get("hub.mode") == "subscribe" and expected and hmac.compare_digest(q.get("hub.verify_token", ""), expected):
        return PlainTextResponse(q.get("hub.challenge", ""))
    raise HTTPException(403, "Verification failed")


def _answer_whatsapp(msg: dict):
    client = whatsapp.client_from_env()
    if client is None:
        return
    print(f"[whatsapp] message from ...{(msg['from'] or '')[-4:]} ({msg['type']})", flush=True)
    client.mark_read(msg["id"])
    if not msg["text"]:
        client.send_text(msg["from"], whatsapp.UNSUPPORTED_REPLY)
        return
    reply = service().handle("whatsapp", msg["from"], msg["text"], display_name=msg.get("name"))
    if reply.text:
        try:
            client.send_text(msg["from"], reply.text)
        except whatsapp.WhatsAppError as exc:
            print(f"[whatsapp] send to ...{msg['from'][-4:]} failed: {exc}", flush=True)


@app.post("/webhooks/whatsapp")
async def whatsapp_webhook(request: Request, background: BackgroundTasks):
    raw = await request.body()
    if not whatsapp.verify_signature(os.environ.get("WHATSAPP_APP_SECRET", ""), raw,
                                     request.headers.get("x-hub-signature-256", "")):
        raise HTTPException(401, "Bad signature")
    try:
        payload = json.loads(raw)
    except ValueError:
        raise HTTPException(400, "Bad JSON")
    for msg in whatsapp.parse_messages(payload):
        if msg["from"] and _seen.add(msg["id"]):
            background.add_task(_answer_whatsapp, msg)   # reply after Meta gets its fast 200
    return {"ok": True}
