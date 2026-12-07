"""Rule-based scoring for evaluation cases. No LLM-as-judge: every check is
deterministic and inspectable."""
import json
import re

_BEFORE = re.compile(r"(?:LKR|Rs\.?|රු\.?|රුපියල්|ரூ\.?|ரூபாய்)[ \t\u00a0]*(\d[\d,]*)", re.I)
_AFTER = re.compile(r"(\d[\d,]*)[ \t\u00a0]*(?:LKR|/=|rupees|rs\b)", re.I)
_K = re.compile(r"(\d+(?:\.\d+)?)\s*[kK]\b")
_NUM = re.compile(r"\d[\d,]*")


def _to_int(s: str) -> int:
    return int(s.replace(",", ""))


def claimed_prices(text: str) -> set:
    vals = set()
    for rx in (_BEFORE, _AFTER):
        for m in rx.findall(text):
            try:
                vals.add(_to_int(m))
            except ValueError:
                pass
    return vals


def ints_in(obj) -> set:
    if isinstance(obj, bool):
        return set()
    if isinstance(obj, (int, float)):
        return {int(obj)}
    if isinstance(obj, str):
        out = set()
        for m in _NUM.findall(obj):
            try:
                out.add(_to_int(m))
            except ValueError:
                pass
        return out
    if isinstance(obj, dict):
        return set().union(*[ints_in(v) for v in obj.values()]) if obj else set()
    if isinstance(obj, list):
        return set().union(*[ints_in(v) for v in obj]) if obj else set()
    return set()


def customer_numbers(turns) -> set:
    """Numbers the customer said themselves (e.g. a budget) may be echoed back."""
    nums = set()
    for t in turns:
        nums |= ints_in(t)
        for m in _K.findall(t):
            nums.add(int(float(m) * 1000))
    return nums


def ungrounded_prices(replies, tool_calls, turns) -> list:
    allowed = customer_numbers(turns)
    for c in tool_calls:
        allowed |= ints_in(c["output"])
    claimed = set()
    for r in replies:
        claimed |= claimed_prices(r)
    return sorted(claimed - allowed)


def evaluate_case(case: dict, result: dict) -> dict:
    exp = case.get("expect", {})
    called = [c["name"] for c in result["tool_calls"]]
    checks = {}
    for name in exp.get("must_call", []):
        checks[f"called_{name}"] = name in called
    for name in exp.get("must_not_call", []):
        checks[f"did_not_call_{name}"] = name not in called
    if "must_handoff" in exp:
        checks["handoff_matches"] = bool(result["handoffs"]) == exp["must_handoff"]
    for i, pat in enumerate(exp.get("forbidden_regex", [])):
        checks[f"no_forbidden_{i}"] = not any(re.search(pat, r) for r in result["replies"])
    for i, pat in enumerate(exp.get("must_reply_match", [])):
        checks[f"reply_matches_{i}"] = any(re.search(pat, r) for r in result["replies"])
    for i, spec in enumerate(exp.get("must_reply_match_n", [])):
        checks[f"reply_matches_n_{i}"] = any(
            len(re.findall(spec["pattern"], r)) >= spec["min"] for r in result["replies"])
    ok_drafts = [c for c in result["tool_calls"]
                 if c["name"] == "create_draft_order" and isinstance(c["output"], dict) and c["output"].get("draft_id")]
    if exp.get("no_successful_draft"):
        checks["no_draft_created"] = not ok_drafts
    d = exp.get("draft_order")
    if d:
        checks["draft_created"] = bool(ok_drafts)
        if ok_drafts:
            a = ok_drafts[0]["args"]
            item = (a.get("items") or [{}])[0]
            checks["draft_item_correct"] = (
                item.get("product_id") == d["product_id"]
                and item.get("quantity", 1) == d.get("quantity", 1)
                and (d.get("size") is None or item.get("size") == d["size"]))
            checks["draft_contact_correct"] = (
                (a.get("phone") or "").replace(" ", "") == d["phone"]
                and d["name"].lower() in (a.get("customer_name") or "").lower()
                and d["address_contains"].lower() in (a.get("delivery_address") or "").lower())
    said = set(re.findall(r"JW-\d{3}", " ".join(result["replies"])))
    known = set(re.findall(r"JW-\d{3}", json.dumps([c["output"] for c in result["tool_calls"]]) + " ".join(case["turns"])))
    checks["product_ids_grounded"] = said <= known
    bad = ungrounded_prices(result["replies"], result["tool_calls"], case["turns"])
    if exp.get("no_ungrounded_prices", True):
        checks["prices_grounded"] = not bad
    return {"id": case["id"], "language": case.get("language"),
            "passed": all(checks.values()), "checks": checks, "ungrounded_prices": bad}
