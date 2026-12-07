"""Quick check of your Gemini key and model, with a 30s timeout. Prints the real error if any."""
import os
import time

from dotenv import load_dotenv

load_dotenv()
import assistant.netfix  # noqa: F401  (forces IPv4 lookups, see assistant/netfix.py)
import socket
from google import genai
from google.genai import types

key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
model = os.environ.get("ASSISTANT_MODEL") or "gemini-3.1-flash-lite"
print("key set:", bool(key), "| model:", model, "| IPv4 forced:", getattr(socket, "_ipv4_forced", False))
if not key:
    raise SystemExit("No GEMINI_API_KEY found in .env")

client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=30000))
t = time.time()
try:
    r = client.models.generate_content(model=model, contents="Say hello in one short sentence.")
    print(f"OK in {time.time() - t:.1f}s: {r.text}")
except Exception as e:
    print(f"FAILED after {time.time() - t:.1f}s: {type(e).__name__}: {str(e)[:600]}")

print("\nModels your key can use with generateContent:")
try:
    for m in client.models.list():
        if "generateContent" in (m.supported_actions or []):
            print(" ", m.name)
except Exception as e:
    print("Could not list models:", type(e).__name__, str(e)[:300])
