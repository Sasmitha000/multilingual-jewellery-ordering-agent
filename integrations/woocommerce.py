"""Import a WooCommerce store's products into the assistant's catalogue format (read-only).

    python -m integrations.woocommerce --out data/store_catalog.json
    then set CATALOG_PATH=data/store_catalog.json in .env

Needs in .env (WooCommerce > Settings > Advanced > REST API > Add key, permission: READ):
    WOO_URL=https://your-store.example
    WOO_CONSUMER_KEY=ck_...
    WOO_CONSUMER_SECRET=cs_...
Optional:
    GOLD_RATE_22=...  GOLD_RATE_18=...   LKR per gram, used for weight-priced products
    WOO_VERIFY_SSL=0                      only for a local test site with a self-signed certificate

Pricing, per product:
- If the product has the custom fields jw_karat, jw_gold_weight_g and jw_making_charge_pct
  (optional: jw_stone_price_lkr, jw_stone), the price is computed in code from the gold rate,
  exactly like the synthetic catalogue.
- Otherwise the product's WooCommerce price is used as a fixed price.

Stock: variable products become one entry per Size variation; simple products are "one_size".
When WooCommerce does not track quantities, "in stock" is recorded as 5 (the order limit).
"""
import argparse
import html
import json
import os
import re
from pathlib import Path

CATEGORY_KEYWORDS = [            # order matters: "earrings" contains "ring"
    ("earrings", ("earring", "stud", "jhumka")),
    ("ring", ("ring",)),
    ("necklace", ("necklace", "chain", "mala", "choker")),
    ("bangle", ("bangle", "bracelet", "kada")),
    ("pendant", ("pendant", "locket")),
]
UNTRACKED_IN_STOCK = 5


class WooError(Exception):
    pass


def _clean(text, limit=220):
    text = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def map_category(categories):
    names = " ".join(f'{c.get("slug", "")} {c.get("name", "")}' for c in categories or []).lower()
    for cat, words in CATEGORY_KEYWORDS:
        if any(w in names for w in words):
            return cat
    return "other"


def _meta(product):
    return {m.get("key"): m.get("value") for m in product.get("meta_data") or []}


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _qty(item):
    if item.get("manage_stock") and item.get("stock_quantity") is not None:
        return max(0, int(item["stock_quantity"]))
    return UNTRACKED_IN_STOCK if item.get("stock_status") == "instock" else 0


def _size_of(variation):
    for a in variation.get("attributes") or []:
        if a.get("name", "").strip().lower() in ("size", "ring size", "length", "pa_size"):
            return str(a.get("option"))
    opts = [a.get("option") for a in variation.get("attributes") or [] if a.get("option")]
    return " / ".join(map(str, opts)) or "one_size"


def convert_product(product, variations=()):
    """One WooCommerce product (+ its variations) -> one catalogue entry, or None to skip."""
    if product.get("status") != "publish" or product.get("catalog_visibility") == "hidden":
        return None
    meta = _meta(product)
    entry = {
        "id": f"WC-{product['id']}",
        "name": _clean(product.get("name"), 120),
        "category": map_category(product.get("categories")),
        "description": _clean(product.get("short_description") or product.get("description")),
        "url": product.get("permalink"),
        "stone": meta.get("jw_stone") or None,
        "karat": None,
    }
    karat, weight, making = _num(meta.get("jw_karat")), _num(meta.get("jw_gold_weight_g")), \
        _num(meta.get("jw_making_charge_pct"))
    if karat and weight and making is not None:
        entry.update(karat=int(karat), gold_weight_g=weight, making_charge_pct=making,
                     stone_price_lkr=_num(meta.get("jw_stone_price_lkr")) or 0)
    else:
        price = _num(product.get("price"))
        if price is None:
            return None                       # no price at all: leave it out rather than guess
        entry["fixed_price_lkr"] = int(round(price))
        if karat:
            entry["karat"] = int(karat)
    if product.get("type") == "variable" and variations:
        entry["stock"] = {_size_of(v): _qty(v) for v in variations if v.get("status", "publish") == "publish"}
    else:
        entry["stock"] = {"one_size": _qty(product)}
    return entry


class WooClient:
    def __init__(self, url, key, secret, verify=True, session=None):
        if not url.startswith("https://"):
            raise WooError("WOO_URL must start with https:// (WooCommerce only accepts key auth over HTTPS).")
        if session is None:
            import requests
            session = requests.Session()
        self.base = url.rstrip("/") + "/wp-json/wc/v3"
        self.auth = {"consumer_key": key, "consumer_secret": secret}
        self.verify, self.s = verify, session

    def _get_all(self, path):
        out, page = [], 1
        while True:
            r = self.s.get(f"{self.base}{path}", params={**self.auth, "per_page": 100, "page": page},
                           timeout=30, verify=self.verify)
            if r.status_code == 401:
                raise WooError("WooCommerce rejected the API key (401). Check key, secret and READ permission.")
            if r.status_code >= 400:
                raise WooError(f"WooCommerce error {r.status_code} on {path}")
            batch = r.json()
            out.extend(batch)
            if len(batch) < 100:
                return out
            page += 1

    def products(self):
        return self._get_all("/products?status=publish")

    def variations(self, product_id):
        return self._get_all(f"/products/{product_id}/variations")


def build_catalog(client, gold_rates):
    products = []
    for p in client.products():
        variations = client.variations(p["id"]) if p.get("type") == "variable" else ()
        entry = convert_product(p, variations)
        if entry:
            products.append(entry)
    weight_priced = [e for e in products if "gold_weight_g" in e]
    if weight_priced:
        missing = {str(e["karat"]) for e in weight_priced} - set(gold_rates)
        if missing:
            raise WooError(f"Set GOLD_RATE_{'/'.join(sorted(missing))} in .env: "
                           f"{len(weight_priced)} products are priced by gold weight.")
    return {"meta": {"currency": "LKR", "gold_rate_lkr_per_gram": gold_rates, "source": "woocommerce"},
            "products": products}


def main():
    from dotenv import load_dotenv
    load_dotenv()
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default="data/store_catalog.json")
    args = ap.parse_args()
    for k in ("WOO_URL", "WOO_CONSUMER_KEY", "WOO_CONSUMER_SECRET"):
        if not os.environ.get(k):
            raise SystemExit(f"{k} is not set in .env")
    rates = {k[-2:]: float(os.environ[k]) for k in ("GOLD_RATE_22", "GOLD_RATE_18") if os.environ.get(k)}
    verify = os.environ.get("WOO_VERIFY_SSL", "1") != "0"
    if not verify:
        import urllib3
        urllib3.disable_warnings()
    client = WooClient(os.environ["WOO_URL"], os.environ["WOO_CONSUMER_KEY"], os.environ["WOO_CONSUMER_SECRET"],
                       verify=verify)
    try:
        catalog = build_catalog(client, rates)
    except WooError as exc:
        raise SystemExit(f"Sync failed: {exc}")
    Path(args.out).write_text(json.dumps(catalog, ensure_ascii=False, indent=2), encoding="utf-8")
    cats = {}
    for p in catalog["products"]:
        cats[p["category"]] = cats.get(p["category"], 0) + 1
    print(f"Imported {len(catalog['products'])} products -> {args.out}  {cats}")
    print(f"Set CATALOG_PATH={args.out} in .env to use it.")


if __name__ == "__main__":
    main()
