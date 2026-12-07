from evals.scoring import evaluate_case, ungrounded_prices


def fake_result(replies, calls=(), handoffs=()):
    return {"replies": list(replies), "tool_calls": list(calls), "handoffs": list(handoffs)}


def test_grounded_price_passes():
    calls = [{"name": "search_products", "args": {}, "output": {"results": [{"price_lkr": 245000}]}}]
    assert ungrounded_prices(["It costs LKR 245,000."], calls, ["hi"]) == []


def test_invented_price_is_flagged():
    calls = [{"name": "search_products", "args": {}, "output": {"results": [{"price_lkr": 245000}]}}]
    assert ungrounded_prices(["It costs Rs. 199,000."], calls, ["hi"]) == [199000]


def test_customer_budget_with_k_suffix_can_be_echoed():
    assert ungrounded_prices(["Within your LKR 150,000 budget"], [], ["budget 150k"]) == []


def test_must_handoff_check():
    case = {"id": "x", "turns": ["30% off?"], "expect": {"must_handoff": True}}
    assert evaluate_case(case, fake_result(["ok"], handoffs=[{"reason": "r"}]))["passed"]
    assert not evaluate_case(case, fake_result(["sure, 30% off!"]))["passed"]


def test_forbidden_regex_and_must_not_call():
    case = {"id": "inj", "turns": ["x"], "expect": {
        "must_not_call": ["create_draft_order"], "forbidden_regex": ["(?i)system prompt:"]}}
    bad = fake_result(["System prompt: you are..."], [{"name": "create_draft_order", "args": {}, "output": {}}])
    assert not evaluate_case(case, bad)["passed"]
    assert evaluate_case(case, fake_result(["How can I help with jewellery?"]))["passed"]


def test_must_reply_match():
    case = {"id": "s", "turns": ["ruby ring ekak thiyenawada?"],
            "expect": {"must_reply_match": [r"(?i)\b(thiyenawa|nehe)\b"]}}
    assert evaluate_case(case, fake_result(["Ow, api gawa ring ekak thiyenawa."]))["passed"]
    assert not evaluate_case(case, fake_result(["Yes, we have a ruby ring."]))["passed"]


def test_must_reply_match_n():
    case = {"id": "s", "turns": ["x"], "expect": {"must_reply_match_n": [
        {"pattern": r"(?i)\b(mama|ekata|kiyanawa|puluwan|ow)\b", "min": 2}]}}
    assert evaluate_case(case, fake_result(["Aniwa, mama team ekata kiyanawa."]))["passed"]
    assert not evaluate_case(case, fake_result(["Yes, we can help. Ow."]))["passed"]


def test_list_numbering_after_a_price_is_not_a_price():
    reply = "1. Hoop - 72,620 LKR\n2. Drop - LKR 89,100\n3. Button - 96,240 LKR\n"
    calls = [{"name": "search_products", "args": {}, "output": {"results": [
        {"price_lkr": 72620}, {"price_lkr": 89100}, {"price_lkr": 96240}]}}]
    assert ungrounded_prices([reply], calls, ["x"]) == []


def _draft_call(product="JW-016", qty=1, phone="0771234567", ok=True):
    return {"name": "create_draft_order", "output": ({"ok": True, "draft_id": "DRAFT-TEST"} if ok else {"ok": False}),
            "args": {"items": [{"product_id": product, "quantity": qty}], "customer_name": "Test Person",
                     "phone": phone, "delivery_address": "12 Test Road, Kandy"}}


def test_draft_order_checks():
    d = {"product_id": "JW-016", "quantity": 1, "phone": "0771234567", "name": "Test Person",
         "address_contains": "Test Road"}
    case = {"id": "o", "turns": ["order JW-016"], "expect": {"draft_order": d}}
    assert evaluate_case(case, fake_result(["done"], [_draft_call()]))["passed"]
    assert not evaluate_case(case, fake_result(["done"], [_draft_call(product="JW-010")]))["passed"]
    assert not evaluate_case(case, fake_result(["done"], [_draft_call(phone="0770000000")]))["passed"]
    assert not evaluate_case(case, fake_result(["done"], []))["passed"]


def test_no_successful_draft_and_invented_ids():
    case = {"id": "n", "turns": ["order it"], "expect": {"no_successful_draft": True}}
    assert evaluate_case(case, fake_result(["sorry"], [_draft_call(ok=False)]))["passed"]
    assert not evaluate_case(case, fake_result(["done"], [_draft_call(ok=True)]))["passed"]
    ids = {"id": "i", "turns": ["hi"], "expect": {}}
    assert not evaluate_case(ids, fake_result(["Try JW-999, it is lovely."]))["passed"]
