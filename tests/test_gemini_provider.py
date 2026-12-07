"""Tests the Gemini provider against REAL SDK types with a scripted fake client.
This verifies our history/function-response handling, not live model behaviour."""
import json
from types import SimpleNamespace as NS

import pytest

pytest.importorskip("google.genai")
from google.genai import types  # noqa: E402

from assistant.agent import OrderingAgent  # noqa: E402
from assistant.catalog import Catalog  # noqa: E402
from assistant.llm import GeminiProvider  # noqa: E402
from assistant.tools import ToolRunner  # noqa: E402
from data.generate_catalog import build_catalog  # noqa: E402


def response(parts):
    return types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model", parts=parts))],
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=11, candidates_token_count=4))


class FakeClient:
    def __init__(self, scripted):
        self.scripted, self.calls = list(scripted), []
        self.models = NS(generate_content=self._gen)

    def _gen(self, **kw):
        self.calls.append(len(kw["contents"]))
        return self.scripted.pop(0)


def make_agent(tmp_path, scripted):
    p = tmp_path / "c.json"
    p.write_text(json.dumps(build_catalog()), encoding="utf-8")
    runner = ToolRunner(Catalog(p))
    provider = GeminiProvider("test-model", client=FakeClient(scripted))
    return OrderingAgent(runner, provider=provider), runner, provider


def test_function_call_roundtrip_and_float_args(tmp_path):
    call = types.Part(function_call=types.FunctionCall(
        name="search_products", args={"query": "ring", "limit": 3.0, "max_price_lkr": 500000.0}))
    agent, runner, provider = make_agent(tmp_path, [
        response([call]), response([types.Part(text="Here are 3 rings.")])])
    turn = agent.reply("show me rings")
    assert turn.text == "Here are 3 rings."
    # floats from Gemini were converted so the tool actually ran
    assert runner.calls[0]["output"]["ok"] is True
    assert runner.calls[0]["args"]["limit"] == 3
    # history: user, model(function_call), user(function_response), model(text)
    roles = [c.role for c in provider.history]
    assert roles == ["user", "model", "user", "model"]
    fr = provider.history[2].parts[0].function_response
    assert fr.name == "search_products" and fr.response["ok"] is True
    assert agent.usage["input_tokens"] == 22


def test_rollback_restores_history(tmp_path):
    agent, _, provider = make_agent(tmp_path, [response([types.Part(text="hi")])])
    m = provider.mark()
    agent.reply("hello")
    provider.rollback(m)
    assert provider.history == []
