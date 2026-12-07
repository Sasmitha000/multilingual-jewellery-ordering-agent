"""Provider-agnostic tool-using chat agent."""
from dataclasses import dataclass, field

from .config import settings
from .llm import make_provider
from .tools import ToolRunner

FALLBACK = ("Sorry, I'm having trouble with that request. I've passed it to our team "
            "and they will follow up with you.")


@dataclass
class AgentTurn:
    text: str
    tool_calls: list = field(default_factory=list)


class OrderingAgent:
    def __init__(self, runner: ToolRunner, provider=None):
        self.runner = runner
        self.provider = provider or make_provider()
        self.usage = {"input_tokens": 0, "output_tokens": 0}

    def _count(self, step):
        self.usage["input_tokens"] += step.input_tokens
        self.usage["output_tokens"] += step.output_tokens

    def _fail_safe(self, mark, calls_before, reason):
        """Never loop or go silent: escalate to a human and undo the broken turn."""
        self.runner.run("handoff_to_human", {"reason": reason, "summary": "Automatic escalation"})
        self.provider.rollback(mark)
        return AgentTurn(FALLBACK, self.runner.calls[calls_before:])

    def reply(self, user_text: str) -> AgentTurn:
        if hasattr(self.runner, "new_turn"):
            self.runner.new_turn()
        mark = self.provider.mark()
        calls_before = len(self.runner.calls)
        step = self.provider.send_user(user_text)
        rounds = 0
        while True:
            self._count(step)
            if not step.tool_calls:
                if not step.text.strip():
                    return self._fail_safe(mark, calls_before, "model returned an empty response")
                return AgentTurn(step.text.strip(), self.runner.calls[calls_before:])
            if rounds >= settings.max_tool_rounds:
                return self._fail_safe(mark, calls_before, "agent exceeded tool rounds")
            rounds += 1
            results = [(c, self.runner.run(c.name, c.args)) for c in step.tool_calls]
            step = self.provider.send_tool_results(results)
