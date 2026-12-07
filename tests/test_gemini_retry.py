import json
from types import SimpleNamespace as NS

import pytest

pytest.importorskip("google.genai")
from google.genai import errors, types  # noqa: E402

import assistant.llm as llm  # noqa: E402
from assistant.agent import OrderingAgent  # noqa: E402
from assistant.catalog import Catalog  # noqa: E402
from assistant.llm import GeminiProvider  # noqa: E402
from assistant.tools import ToolRunner  # noqa: E402
from data.generate_catalog import build_catalog  # noqa: E402


def _agent(tmp_path, client):
    p = tmp_path / "c.json"
    p.write_text(json.dumps(build_catalog()), encoding="utf-8")
    return OrderingAgent(ToolRunner(Catalog(p)), provider=GeminiProvider("m", client=client))


def _ok():
    return types.GenerateContentResponse(candidates=[types.Candidate(
        content=types.Content(role="model", parts=[types.Part(text="Hello!")]))])


class Quota:
    def __init__(self):
        self.n = 0
        self.models = NS(generate_content=self._gen)

    def _gen(self, **kw):
        self.n += 1
        if self.n == 1:
            raise errors.APIError(429, {"error": {"message": "Quota exceeded. Please retry in 23.03s."}})
        return _ok()


class Fine:
    def __init__(self):
        self.models = NS(generate_content=lambda **kw: _ok())


def test_429_waits_for_the_server_suggested_delay(tmp_path, monkeypatch):
    sleeps = []
    monkeypatch.setattr("assistant.llm.time.sleep", lambda s: sleeps.append(s))
    assert _agent(tmp_path, Quota()).reply("hi").text == "Hello!"
    assert any(24 <= s <= 25 for s in sleeps)


def test_client_side_throttle_spaces_requests(tmp_path, monkeypatch):
    sleeps = []
    monkeypatch.setattr("assistant.llm.time.sleep", lambda s: sleeps.append(s))
    monkeypatch.setenv("GEMINI_MAX_RPM", "6")      # one request per 10 s
    llm._LAST_CALL[0] = 0.0
    agent = _agent(tmp_path, Fine())
    agent.reply("one")
    agent.reply("two")
    assert any(8 <= s <= 10 for s in sleeps)
