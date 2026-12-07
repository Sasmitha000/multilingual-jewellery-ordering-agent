"""Tool schemas exposed to the model, and a runner that records every call."""
import json
import re

from .catalog import CATEGORIES, PHONE_RE, Catalog, OrderBook

TOOLS = [
    {
        "name": "search_products",
        "description": ("Search the store catalogue. Use ENGLISH keywords (translate the customer's words). "
                        "Returns products with server-computed LKR prices and stock status."),
        "input_schema": {"type": "object", "properties": {
            "query": {"type": "string", "description": "English keywords, e.g. 'ruby ring'"},
            "category": {"type": "string", "enum": CATEGORIES},
            "max_price_lkr": {"type": "integer"},
            "karat": {"type": "integer", "enum": [18, 22]},
            "limit": {"type": "integer", "minimum": 1, "maximum": 8}}},
    },
    {
        "name": "get_product",
        "description": "Get full details, price and available sizes for one product id.",
        "input_schema": {"type": "object", "properties": {"product_id": {"type": "string"}},
                         "required": ["product_id"]},
    },
    {
        "name": "check_stock",
        "description": "Check stock for a product, optionally for one size.",
        "input_schema": {"type": "object", "properties": {
            "product_id": {"type": "string"}, "size": {"type": "string"}},
            "required": ["product_id"]},
    },
    {
        "name": "create_draft_order",
        "description": ("Create a DRAFT order. Only call after the customer has explicitly confirmed the items, "
                        "sizes, quantities, their name, phone and full delivery address. Does not take payment."),
        "input_schema": {"type": "object", "properties": {
            "items": {"type": "array", "items": {"type": "object", "properties": {
                "product_id": {"type": "string"}, "size": {"type": "string"},
                "quantity": {"type": "integer", "minimum": 1, "maximum": 5}},
                "required": ["product_id"]}},
            "customer_name": {"type": "string"}, "phone": {"type": "string"},
            "delivery_address": {"type": "string"}, "notes": {"type": "string"}},
            "required": ["items", "customer_name", "phone", "delivery_address"]},
    },
    {
        "name": "handoff_to_human",
        "description": ("Escalate to a human team member: discounts or price negotiation, custom or bespoke work, "
                        "complaints, refunds, payment problems, anything outside the catalogue. On the website the "
                        "team cannot see who the customer is, so include their name and phone/WhatsApp number."),
        "input_schema": {"type": "object", "properties": {
            "reason": {"type": "string"}, "summary": {"type": "string"},
            "customer_name": {"type": "string"},
            "phone": {"type": "string", "description": "Customer's phone or WhatsApp number"},
            "customer_declined_contact": {"type": "boolean",
                                          "description": "True only if the customer refused to share a number"}},
            "required": ["reason", "summary"]},
    },
]


def _intify(obj):
    """Gemini returns whole numbers as floats (1.0). Convert them back to int."""
    if isinstance(obj, float) and obj.is_integer():
        return int(obj)
    if isinstance(obj, dict):
        return {k: _intify(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_intify(v) for v in obj]
    return obj


# Channels where the store already knows how to reach the customer (e.g. WhatsApp gives the number).
CHANNELS_WITH_KNOWN_CONTACT = {"whatsapp", "cli"}


class ToolRunner:
    def __init__(self, catalog: Catalog, on_call=None, channel="cli"):
        self.channel = channel
        self.on_call = on_call
        self.catalog = catalog
        self.orders = OrderBook(catalog)
        self.calls = []      # {"name", "args", "output"}
        self.handoffs = []   # {"reason", "summary"}

    def run(self, name: str, args: dict) -> str:
        args = _intify(args or {})
        try:
            out = self._dispatch(name, args)
        except Exception as exc:  # tool errors go back to the model, not the customer
            out = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        entry = {"name": name, "args": args, "output": out}
        self.calls.append(entry)
        if self.on_call:
            self.on_call(entry)
        return json.dumps(out, ensure_ascii=False)

    def _dispatch(self, name, a):
        if name == "search_products":
            return {"ok": True, "results": self.catalog.search(
                a.get("query", ""), a.get("category"), a.get("max_price_lkr"),
                a.get("karat"), a.get("limit", 5))}
        if name == "get_product":
            p = self.catalog.get(a["product_id"])
            return {"ok": True, "product": p} if p else {"ok": False, "error": "Unknown product"}
        if name == "check_stock":
            return self.catalog.check_stock(a["product_id"], a.get("size"))
        if name == "create_draft_order":
            return self.orders.create_draft(a.get("items"), a.get("customer_name"), a.get("phone"),
                                            a.get("delivery_address"), a.get("notes", ""))
        if name == "handoff_to_human":
            phone = re.sub(r"[\s-]", "", str(a.get("phone") or ""))
            has_phone = bool(PHONE_RE.match(phone))
            if (self.channel not in CHANNELS_WITH_KNOWN_CONTACT and not has_phone
                    and not a.get("customer_declined_contact")):
                return {"ok": False, "status": "NEED_CONTACT",
                        "error": "Ask for the customer's name and phone/WhatsApp number first, then call again."}
            self.handoffs.append({"reason": a.get("reason"), "summary": a.get("summary"),
                                  "customer_name": (a.get("customer_name") or "").strip() or None,
                                  "phone": phone if has_phone else None})
            return {"ok": True, "status": "HANDOFF_RECORDED"}
        return {"ok": False, "error": f"Unknown tool {name}"}


class ConfirmingToolRunner(ToolRunner):
    """Two-step ordering enforced in code, not left to the model.

    The first create_draft_order for a given order only returns AWAITING_CUSTOMER_CONFIRMATION
    (nothing is stored). A draft is created only if the SAME order is submitted again in a
    LATER customer message, i.e. after the customer has seen the read-back and replied.
    """

    def __init__(self, catalog, on_call=None, channel="cli"):
        super().__init__(catalog, on_call, channel)
        self.turn = 0
        self.pending = {}  # order signature -> turn in which it was first presented

    def new_turn(self):
        self.turn += 1

    @staticmethod
    def _sig(a):
        items = sorted((str(i.get("product_id")), str(i.get("size") or ""), int(i.get("quantity") or 1))
                       for i in (a.get("items") or []))
        norm = lambda t: re.sub(r"[^a-z0-9]", "", str(t or "").lower())
        return repr((items, norm(a.get("customer_name")), norm(a.get("phone")), norm(a.get("delivery_address"))))

    def _dispatch(self, name, a):
        out = super()._dispatch(name, a)
        if name != "create_draft_order" or not out.get("ok"):
            return out
        sig = self._sig(a)
        first = self.pending.get(sig)
        if first is not None and first < self.turn:
            del self.pending[sig]
            return out                      # confirmed in a later message: keep the draft
        self.orders.drafts.pop()            # not confirmed yet: discard it
        self.pending.setdefault(sig, self.turn)
        waiting = {k: v for k, v in out.items() if k != "draft_id"}
        waiting["status"] = "AWAITING_CUSTOMER_CONFIRMATION"
        return waiting
