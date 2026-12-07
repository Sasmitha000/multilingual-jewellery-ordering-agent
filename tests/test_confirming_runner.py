import json

import pytest

from assistant.agent import OrderingAgent
from assistant.catalog import Catalog
from assistant.llm import LLMStep, ToolCall
from assistant.tools import ConfirmingToolRunner
from data.generate_catalog import build_catalog

ORDER = {"items": [{"product_id": "JW-016", "size": "one_size", "quantity": 1}],
         "customer_name": "Test Person", "phone": "0771234567", "delivery_address": "12 Test Road, Kandy"}


@pytest.fixture
def runner(tmp_path):
    p = tmp_path / "c.json"
    p.write_text(json.dumps(build_catalog()), encoding="utf-8")
    return ConfirmingToolRunner(Catalog(p))


def call(runner, **override):
    return json.loads(runner.run("create_draft_order", {**ORDER, **override}))


def test_first_call_only_awaits_confirmation(runner):
    runner.new_turn()
    out = call(runner)
    assert out["status"] == "AWAITING_CUSTOMER_CONFIRMATION" and "draft_id" not in out
    assert runner.orders.drafts == []


def test_same_message_cannot_confirm_itself(runner):
    runner.new_turn()
    call(runner)
    assert "draft_id" not in call(runner)
    assert runner.orders.drafts == []


def test_later_message_creates_the_draft(runner):
    runner.new_turn()
    call(runner)
    runner.new_turn()
    out = call(runner)
    assert out["draft_id"].startswith("DRAFT-") and len(runner.orders.drafts) == 1


def test_formatting_differences_still_match_but_changed_details_do_not(runner):
    runner.new_turn()
    call(runner)
    runner.new_turn()
    assert "draft_id" in call(runner, delivery_address="12 test road Kandy", phone="077 123 4567")
    runner.new_turn()
    call(runner, delivery_address="99 Other Street, Galle")
    runner.new_turn()
    assert "draft_id" not in call(runner, delivery_address="1 Different Lane, Matara")


def test_invalid_orders_still_return_errors(runner):
    runner.new_turn()
    assert call(runner, phone="123")["ok"] is False


class Scripted:
    def __init__(self, steps):
        self.steps, self.history = list(steps), []

    def mark(self):
        return len(self.history)

    def rollback(self, mark):
        del self.history[mark:]

    def send_user(self, text):
        return self.steps.pop(0)

    def send_tool_results(self, results):
        return self.steps.pop(0)


def test_agent_advances_the_turn_counter(runner):
    steps = [LLMStep(tool_calls=[ToolCall("1", "create_draft_order", ORDER)]), LLMStep(text="Please confirm"),
             LLMStep(tool_calls=[ToolCall("2", "create_draft_order", ORDER)]), LLMStep(text="Done")]
    agent = OrderingAgent(runner, provider=Scripted(steps))
    agent.reply("here are my details")
    assert runner.orders.drafts == []
    agent.reply("yes, confirm")
    assert runner.turn == 2 and len(runner.orders.drafts) == 1
