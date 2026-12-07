import json

import pytest

from assistant.catalog import Catalog
from assistant.tools import ToolRunner
from data.generate_catalog import build_catalog


@pytest.fixture
def runner(tmp_path):
    p = tmp_path / "catalog.json"
    p.write_text(json.dumps(build_catalog()), encoding="utf-8")
    return ToolRunner(Catalog(p))


def test_catalog_is_deterministic():
    assert build_catalog(seed=42) == build_catalog(seed=42)
    assert len(build_catalog()["products"]) == 40


def test_price_is_computed_from_weight_rate_making_and_stone(runner):
    p = {"karat": 22, "gold_weight_g": 10.0, "making_charge_pct": 10, "stone_price_lkr": 0}
    assert runner.catalog.price(p) == 330000  # 10g * 30000 * 1.10


def test_search_respects_budget_and_category(runner):
    res = runner.catalog.search("", category="ring", max_price_lkr=200000)
    assert res and all(r["category"] == "ring" and r["price_lkr"] <= 200000 for r in res)


def _in_stock_item(runner):
    for p in runner.catalog.products.values():
        for size, q in p["stock"].items():
            if q > 0:
                return p["id"], size
    raise AssertionError("no stock in catalogue")


def test_draft_order_happy_path_and_total(runner):
    pid, size = _in_stock_item(runner)
    out = json.loads(runner.run("create_draft_order", {
        "items": [{"product_id": pid, "size": size, "quantity": 1}],
        "customer_name": "Test User", "phone": "+94771234567",
        "delivery_address": "12 Test Road, Kandy"}))
    assert out["ok"] and out["status"] == "PENDING_HUMAN_CONFIRMATION"
    assert out["total_lkr"] == runner.catalog.price(runner.catalog.products[pid])


def test_draft_order_rejects_bad_input(runner):
    out = json.loads(runner.run("create_draft_order", {
        "items": [{"product_id": "NOPE"}], "customer_name": "", "phone": "123",
        "delivery_address": "x"}))
    assert not out["ok"] and len(out["errors"]) >= 3


def test_draft_order_rejects_out_of_stock(runner):
    pid = next(iter(runner.catalog.products))
    p = runner.catalog.products[pid]
    size = next(iter(p["stock"]))
    p["stock"][size] = 0
    out = json.loads(runner.run("create_draft_order", {
        "items": [{"product_id": pid, "size": size, "quantity": 1}],
        "customer_name": "T", "phone": "0771234567", "delivery_address": "1 Long Street, Galle"}))
    assert not out["ok"]


def test_handoff_is_recorded(runner):
    runner.run("handoff_to_human", {"reason": "discount", "summary": "wants 30% off"})
    assert runner.handoffs and runner.handoffs[0]["reason"] == "discount"


def test_unknown_tool_does_not_crash(runner):
    assert json.loads(runner.run("does_not_exist", {}))["ok"] is False


def test_float_args_from_gemini_are_converted(runner):
    out = json.loads(runner.run("search_products", {"query": "ring", "limit": 2.0, "max_price_lkr": 300000.0}))
    assert out["ok"] and len(out["results"]) <= 2


def test_search_without_query_returns_cheapest_first(runner):
    prices = [r["price_lkr"] for r in runner.catalog.search("", category="necklace", limit=8)]
    assert prices == sorted(prices)
