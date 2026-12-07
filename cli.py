"""Terminal chat simulator (no WhatsApp needed). Shows tool calls so you can see grounding."""
from assistant.agent import OrderingAgent
from assistant.catalog import Catalog
from assistant.config import settings
from assistant.llm import LLMError
from assistant.tools import ConfirmingToolRunner


def main():
    try:
        runner = ConfirmingToolRunner(Catalog(settings.catalog_path),
                            on_call=lambda c: print(f"   [tool] {c['name']} {c['args']}", flush=True))
        agent = OrderingAgent(runner)
    except LLMError as exc:
        raise SystemExit(f"Setup error: {exc}")
    print(f"Jewellery ordering assistant | provider={settings.provider} model={settings.model}")
    print("Synthetic catalogue. Ctrl+C to quit.\n")
    while True:
        try:
            text = input("You: ").strip()
        except (KeyboardInterrupt, EOFError):
            break
        if not text:
            continue
        mark = agent.provider.mark()
        print("   ...thinking", flush=True)
        try:
            turn = agent.reply(text)
        except LLMError as exc:
            agent.provider.rollback(mark)
            print(f"[API error] {exc}\n")
            continue
        print(f"Bot: {turn.text}\n")


if __name__ == "__main__":
    main()
