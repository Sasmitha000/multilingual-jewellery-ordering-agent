"""Catalogue access, server-side pricing, stock checks and draft orders.

All money maths happens here, in code. The language model never computes or
invents a price: it can only relay numbers returned by these functions.
"""
import json
import re
import uuid
from pathlib import Path

CATEGORIES = ["ring", "earrings", "necklace", "bangle", "pendant", "other"]
PHONE_RE = re.compile(r"^\+?\d{9,15}$")


class Catalog:
    def __init__(self, path):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        self.meta = data["meta"]
        self.products = {p["id"]: p for p in data["products"]}

    def price(self, p: dict) -> int:
        if p.get("fixed_price_lkr") is not None:   # e.g. imported from a WooCommerce price
            return int(p["fixed_price_lkr"])
        rate = self.meta["gold_rate_lkr_per_gram"][str(p["karat"])]
        gold = p["gold_weight_g"] * rate
        making = gold * p["making_charge_pct"] / 100
        return int(round(gold + making + p.get("stone_price_lkr", 0), -1))

    def view(self, p: dict) -> dict:
        return {
            "id": p["id"], "name": p["name"], "category": p["category"],
            "karat": p.get("karat"), "stone": p.get("stone"), "description": p.get("description", ""),
            "gold_weight_g": p.get("gold_weight_g"), "price_lkr": self.price(p),
            "sizes_in_stock": [s for s, q in p["stock"].items() if q > 0],
            "in_stock": any(q > 0 for q in p["stock"].values()),
            **({"url": p["url"]} if p.get("url") else {}),
        }

    def search(self, query="", category=None, max_price_lkr=None, karat=None, limit=5) -> list:
        tokens = [t for t in re.findall(r"[a-z0-9]+", query.lower()) if t not in {"a", "the", "of", "with", "gold"}]
        scored = []
        for p in self.products.values():
            if category and p["category"] != category:
                continue
            if karat and p.get("karat") != karat:
                continue
            if max_price_lkr is not None and self.price(p) > max_price_lkr:
                continue
            hay = f'{p["name"]} {p.get("description", "")} {p.get("stone") or ""} {p["category"]}'.lower()
            score = sum(t in hay for t in tokens)
            if tokens and score == 0:
                continue
            scored.append((score, self.price(p), p))
        scored.sort(key=lambda x: (-x[0], x[1]))
        return [self.view(p) for _, _, p in scored[: max(1, min(limit, 8))]]

    def get(self, product_id: str):
        p = self.products.get(product_id)
        return self.view(p) if p else None

    def check_stock(self, product_id: str, size=None) -> dict:
        p = self.products.get(product_id)
        if not p:
            return {"ok": False, "error": f"Unknown product {product_id}"}
        if size is None:
            return {"ok": True, "product_id": product_id, "stock": p["stock"]}
        if size not in p["stock"]:
            return {"ok": False, "error": f"Size {size} not offered", "valid_sizes": list(p["stock"])}
        return {"ok": True, "product_id": product_id, "size": size, "available": p["stock"][size]}


class OrderBook:
    """Holds DRAFT orders only. Nothing is charged; a human must confirm."""

    def __init__(self, catalog: Catalog):
        self.catalog = catalog
        self.drafts = []

    def create_draft(self, items, customer_name, phone, delivery_address, notes="") -> dict:
        errors, lines = [], []
        if not items:
            errors.append("No items provided")
        for it in items or []:
            p = self.catalog.products.get(it.get("product_id"))
            qty = it.get("quantity", 1)
            size = it.get("size") or ("one_size" if p and "one_size" in p["stock"] else None)
            if not p:
                errors.append(f"Unknown product {it.get('product_id')}")
                continue
            if not isinstance(qty, int) or not 1 <= qty <= 5:
                errors.append(f"Quantity for {p['id']} must be 1-5")
                continue
            if size not in p["stock"]:
                errors.append(f"{p['id']}: choose a valid size {list(p['stock'])}")
                continue
            if p["stock"][size] < qty:
                errors.append(f"{p['id']} size {size}: only {p['stock'][size]} in stock")
                continue
            unit = self.catalog.price(p)
            lines.append({"product_id": p["id"], "name": p["name"], "size": size,
                          "quantity": qty, "unit_price_lkr": unit, "line_total_lkr": unit * qty})
        if not (customer_name or "").strip():
            errors.append("Customer name required")
        if not PHONE_RE.match((phone or "").replace(" ", "")):
            errors.append("A valid phone number is required")
        if len((delivery_address or "").strip()) < 8:
            errors.append("A full delivery address is required")
        if errors:
            return {"ok": False, "errors": errors}
        draft = {
            "ok": True, "draft_id": f"DRAFT-{uuid.uuid4().hex[:8].upper()}",
            "status": "PENDING_HUMAN_CONFIRMATION", "lines": lines,
            "total_lkr": sum(l["line_total_lkr"] for l in lines),
            "customer_name": customer_name.strip(), "phone": phone.strip(),
            "delivery_address": delivery_address.strip(), "notes": notes,
            "payment_taken": False,
        }
        self.drafts.append(draft)
        return draft
