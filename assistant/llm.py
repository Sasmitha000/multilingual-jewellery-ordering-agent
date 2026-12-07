"""Provider layer: one small interface so the agent runs on Gemini or Anthropic.

Each provider owns its conversation history in its native format and exposes:
  send_user(text) / send_tool_results([(ToolCall, json_str)]) -> LLMStep
  mark() / rollback(mark)   (undo a half-finished turn after an error)
"""
import json
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any

from .config import settings
from .prompts import SYSTEM_PROMPT
from .tools import TOOLS


_LAST_CALL = [0.0]  # time of the last Gemini request (client-side rate limiting)


class LLMError(Exception):
    """Provider/API failure with a readable message (never includes secrets)."""


@dataclass
class ToolCall:
    id: Any
    name: str
    args: dict


@dataclass
class LLMStep:
    text: str = ""
    tool_calls: list = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0


class AnthropicProvider:
    def __init__(self, model, client=None):
        try:
            import anthropic
            self._api_error = anthropic.APIError
        except ImportError:
            anthropic, self._api_error = None, ()
        if client is None:
            if not os.environ.get("ANTHROPIC_API_KEY"):
                raise LLMError("ANTHROPIC_API_KEY is not set. Add it to .env")
            client = anthropic.Anthropic()
        self.client, self.model, self.history = client, model, []

    def mark(self):
        return len(self.history)

    def rollback(self, mark):
        del self.history[mark:]

    def send_user(self, text):
        self.history.append({"role": "user", "content": text})
        return self._call()

    def send_tool_results(self, results):
        self.history.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": c.id, "content": out} for c, out in results]})
        return self._call()

    def _call(self):
        try:
            resp = self.client.messages.create(
                model=self.model, max_tokens=settings.max_tokens,
                system=SYSTEM_PROMPT, tools=TOOLS, messages=self.history)
        except self._api_error as exc:
            raise LLMError(str(getattr(exc, "message", exc))) from exc
        self.history.append({"role": "assistant", "content": resp.content})
        return LLMStep(
            text="".join(b.text for b in resp.content if b.type == "text"),
            tool_calls=[ToolCall(b.id, b.name, dict(b.input)) for b in resp.content if b.type == "tool_use"],
            input_tokens=resp.usage.input_tokens, output_tokens=resp.usage.output_tokens)


class GeminiProvider:
    """Google Gen AI SDK, manual function-calling loop.

    The model's own response Content is appended to history unchanged, which
    preserves thought signatures (required by newer Gemini models).
    """

    def __init__(self, model, client=None):
        from google.genai import types
        from google.genai import errors
        self.types, self._api_error = types, errors.APIError
        if client is None:
            key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
            if not key:
                raise LLMError("GEMINI_API_KEY is not set. Add it to .env")
            from google import genai
            client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=60000))
        self.client, self.model, self.history = client, model, []
        declarations = [types.FunctionDeclaration(
            name=t["name"], description=t["description"], parameters_json_schema=t["input_schema"])
            for t in TOOLS]
        self.config = types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            tools=[types.Tool(function_declarations=declarations)],
            # thinking tokens count toward this limit, so leave generous headroom
            max_output_tokens=max(settings.max_tokens, 2048),
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True))

    def mark(self):
        return len(self.history)

    def rollback(self, mark):
        del self.history[mark:]

    def send_user(self, text):
        t = self.types
        self.history.append(t.Content(role="user", parts=[t.Part(text=text)]))
        return self._call()

    def send_tool_results(self, results):
        t = self.types
        # All function responses go in ONE Content, after all the function calls.
        parts = [t.Part.from_function_response(name=c.name, response=json.loads(out), id=c.id)
                 for c, out in results]
        self.history.append(t.Content(role="user", parts=parts))
        return self._call()

    def _call(self):
        resp = None
        min_gap = 60.0 / max(float(os.environ.get("GEMINI_MAX_RPM", "12")), 1.0)
        for attempt in range(6):
            wait = min_gap - (time.time() - _LAST_CALL[0])
            if wait > 0:
                time.sleep(wait)  # stay under the free-tier requests-per-minute limit
            _LAST_CALL[0] = time.time()
            try:
                resp = self.client.models.generate_content(
                    model=self.model, contents=self.history, config=self.config)
                break
            except self._api_error as exc:
                code = getattr(exc, "code", None)
                msg = str(getattr(exc, "message", exc))
                if code in (429, 500, 502, 503, 504) and attempt < 5:
                    m = re.search(r"retry in ([\d.]+)\s*s", msg)
                    time.sleep(min(float(m.group(1)) + 1, 65) if m else 2 ** (attempt + 1))
                    continue
                raise LLMError(f"{code}: {msg}") from exc
            except Exception as exc:  # timeouts / network problems
                raise LLMError(f"{type(exc).__name__}: {exc}") from exc
        um = resp.usage_metadata
        step = LLMStep(
            input_tokens=(um.prompt_token_count or 0) if um else 0,
            output_tokens=((um.candidates_token_count or 0) + (um.thoughts_token_count or 0)) if um else 0)
        cand = resp.candidates[0] if resp.candidates else None
        content = cand.content if cand and cand.content else None
        if content is None:      # blocked or empty response
            return step
        self.history.append(content)
        step.text = "".join(p.text for p in (content.parts or [])
                            if getattr(p, "text", None) and not getattr(p, "thought", False))
        step.tool_calls = [ToolCall(fc.id, fc.name, dict(fc.args or {}))
                           for fc in (resp.function_calls or [])]
        return step


def make_provider():
    if settings.provider == "gemini":
        return GeminiProvider(settings.model)
    if settings.provider == "anthropic":
        return AnthropicProvider(settings.model)
    raise LLMError(f"Unknown ASSISTANT_PROVIDER {settings.provider!r} (use 'gemini' or 'anthropic')")
