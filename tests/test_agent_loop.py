"""Offline tests of the agent loop using a scripted fake provider (no API, no key)."""
import json

from assistant.agent import FALLBACK, OrderingAgent
from assistant.catalog import Catalog
from assistant.llm import LLMStep, ToolCall
from assistant.tools import ToolRunner
from data.generate_catalog import build_catalog


def make_runner(tmp_path):
    p = tmp_path / "c.json"
    p.write_text(json.dumps(build_catalog()), encoding="utf-8")
    return ToolRunner(Catalog(p))


class FakeProvider:
    def __init__(self, steps):
        self.steps, self.history, self.rolled_back = list(steps), [], False

    def mark(self):
        return len(self.history)

    def rollback(self, mark):
        self.rolled_back = True
        del self.history[mark:]

    def send_user(self, text):
        self.history.append(("user", text))
        return self.steps.pop(0)

    def send_tool_results(self, results):
        self.history.append(("tool", results))
        return self.steps.pop(0)


def test_tool_use_then_final_text(tmp_path):
    runner = make_runner(tmp_path)
    steps = [LLMStep(tool_calls=[ToolCall("t1", "search_products", {"query": "ruby ring"})], input_tokens=10, output_tokens=2),
             LLMStep(text="Here are some options.", input_tokens=20, output_tokens=5)]
    agent = OrderingAgent(runner, provider=FakeProvider(steps))
    turn = agent.reply("ruby ring please")
    assert turn.text == "Here are some options."
    assert [c["name"] for c in turn.tool_calls] == ["search_products"]
    assert agent.usage == {"input_tokens": 30, "output_tokens": 7}


def test_runaway_tool_loop_fails_safe_to_human(tmp_path):
    runner = make_runner(tmp_path)
    looping = LLMStep(tool_calls=[ToolCall("t", "search_products", {})])
    provider = FakeProvider([looping] * 20)
    agent = OrderingAgent(runner, provider=provider)
    turn = agent.reply("hello")
    assert turn.text == FALLBACK and runner.handoffs and provider.rolled_back


def test_empty_model_response_escalates(tmp_path):
    runner = make_runner(tmp_path)
    provider = FakeProvider([LLMStep(text="  ")])
    turn = OrderingAgent(runner, provider=provider).reply("hi")
    assert turn.text == FALLBACK and runner.handoffs
