import pytest

from assistant.catalog import Catalog
from integrations.woocommerce import WooClient, WooError, build_catalog, convert_product, map_category

SIMPLE = {"id": 11, "name": "Pearl Studs", "type": "simple", "status": "publish", "price": "45000",
          "permalink": "https://shop.test/p/11", "short_description": "<p>Freshwater &amp; gold</p>",
          "categories": [{"slug": "earrings", "name": "Earrings"}], "manage_stock": True, "stock_quantity": 3,
          "meta_data": []}
WEIGHED = {"id": 12, "name": "Ruby Ring", "type": "variable", "status": "publish", "price": "1",
           "categories": [{"slug": "rings", "name": "Rings"}], "meta_data": [
               {"key": "jw_karat", "value": "22"}, {"key": "jw_gold_weight_g", "value": "4"},
               {"key": "jw_making_charge_pct", "value": "10"}, {"key": "jw_stone_price_lkr", "value": "5000"}]}
VARS = [{"attributes": [{"name": "Size", "option": "7"}], "manage_stock": True, "stock_quantity": 2},
        {"attributes": [{"name": "Size", "option": "9"}], "manage_stock": False, "stock_status": "outofstock"}]


def test_category_mapping_checks_earrings_before_rings():
    assert map_category([{"slug": "earrings"}]) == "earrings"
    assert map_category([{"name": "Gold Rings"}]) == "ring"
    assert map_category([{"name": "Gift cards"}]) == "other"


def test_simple_product_uses_fixed_price():
    e = convert_product(SIMPLE)
    assert e["fixed_price_lkr"] == 45000 and e["stock"] == {"one_size": 3}
    assert e["description"] == "Freshwater & gold" and e["id"] == "WC-11"


def test_weight_priced_variable_product():
    e = convert_product(WEIGHED, VARS)
    assert e["karat"] == 22 and "fixed_price_lkr" not in e and e["stock"] == {"7": 2, "9": 0}


def test_drafts_and_hidden_are_skipped():
    assert convert_product({**SIMPLE, "status": "draft"}) is None
    assert convert_product({**SIMPLE, "catalog_visibility": "hidden"}) is None
    assert convert_product({**SIMPLE, "price": ""}) is None


class FakeResp:
    def __init__(self, data, code=200):
        self._d, self.status_code = data, code

    def json(self):
        return self._d


class FakeSession:
    def __init__(self, code=200):
        self.code = code

    def get(self, url, params, timeout, verify):
        if self.code != 200:
            return FakeResp({}, self.code)
        if url.endswith("/variations"):
            return FakeResp(VARS)
        return FakeResp([SIMPLE, WEIGHED])


def test_build_catalog_end_to_end_prices_in_code(tmp_path):
    import json
    cat = build_catalog(WooClient("https://shop.test", "ck", "cs", session=FakeSession()), {"22": 30000})
    p = tmp_path / "c.json"
    p.write_text(json.dumps(cat), encoding="utf-8")
    c = Catalog(p)
    assert c.get("WC-11")["price_lkr"] == 45000
    assert c.get("WC-12")["price_lkr"] == 137000   # 4g * 30000 * 1.10 + 5000
    assert c.get("WC-12")["sizes_in_stock"] == ["7"]


def test_missing_gold_rate_and_bad_key_are_clear_errors():
    with pytest.raises(WooError, match="GOLD_RATE_22"):
        build_catalog(WooClient("https://shop.test", "ck", "cs", session=FakeSession()), {})
    with pytest.raises(WooError, match="401"):
        build_catalog(WooClient("https://shop.test", "ck", "cs", session=FakeSession(401)), {})
    with pytest.raises(WooError, match="https"):
        WooClient("http://shop.test", "ck", "cs", session=FakeSession())
