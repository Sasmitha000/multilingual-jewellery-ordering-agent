"""Generate a SYNTHETIC jewellery catalogue for development and evaluation.

Nothing here is real client data. Gold rates and stone prices are placeholders;
real stores set their own rates in catalog.json -> meta.
"""
import json
import random
from pathlib import Path

CATEGORY_SPECS = {
    "ring": {"sizes": ["6", "7", "8", "9", "10"], "weight": (2.0, 8.0),
             "names": ["Solitaire Band", "Floral Cluster", "Classic Signet", "Twist Band", "Halo Ring"]},
    "earrings": {"sizes": ["one_size"], "weight": (1.5, 6.0),
                 "names": ["Stud", "Jhumka Drop", "Hoop", "Chandelier Drop", "Button"]},
    "necklace": {"sizes": ["16in", "18in", "20in"], "weight": (8.0, 30.0),
                 "names": ["Chain", "Pendant Necklace", "Rope Chain", "Collar", "Beaded Chain"]},
    "bangle": {"sizes": ["2.4", "2.6", "2.8"], "weight": (10.0, 35.0),
               "names": ["Plain Bangle", "Carved Bangle", "Kada", "Twisted Bangle", "Filigree Bangle"]},
    "pendant": {"sizes": ["one_size"], "weight": (1.0, 6.0),
                "names": ["Lotus Pendant", "Heart Pendant", "Teardrop Pendant", "Leaf Pendant", "Star Pendant"]},
}
STONES = [("none", 0), ("ruby", 45000), ("blue sapphire", 120000),
          ("moonstone", 15000), ("pearl", 12000), ("cubic zirconia", 3000)]


def build_catalog(seed: int = 42, per_category: int = 8) -> dict:
    rng = random.Random(seed)
    products, n = [], 1
    for category, spec in CATEGORY_SPECS.items():
        for _ in range(per_category):
            stone, stone_price = rng.choice(STONES)
            karat = rng.choice([18, 22])
            name = rng.choice(spec["names"])
            desc = f"{karat}kt gold {name.lower()}" + ("" if stone == "none" else f" set with {stone}")
            products.append({
                "id": f"JW-{n:03d}",
                "name": f"{name}" + ("" if stone == "none" else f" ({stone})"),
                "category": category,
                "karat": karat,
                "stone": stone,
                "description": desc,
                "gold_weight_g": round(rng.uniform(*spec["weight"]), 1),
                "making_charge_pct": rng.choice([8, 10, 12, 15]),
                "stone_price_lkr": stone_price,
                "stock": {s: rng.choice([0, 0, 1, 2, 3, 5]) for s in spec["sizes"]},
            })
            n += 1
    return {
        "meta": {
            "currency": "LKR",
            "gold_rate_lkr_per_gram": {"22": 30000, "18": 24500},
            "note": "SYNTHETIC placeholder rates for testing only. Set real rates per store.",
        },
        "products": products,
    }


if __name__ == "__main__":
    out = Path(__file__).with_name("catalog.json")
    out.write_text(json.dumps(build_catalog(), indent=2), encoding="utf-8")
    print(f"Wrote {out}")
