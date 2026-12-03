#!/usr/bin/env python3
"""Check that the backend can see your LLM key, then make one real test call.

Run it with the backend's virtual environment active, from anywhere in the project:

    python scripts/check_llm.py

It reads configuration exactly the way the backend does, so whatever it reports is
what `uvicorn app.main:app` will see. It never prints your key.
"""
from __future__ import annotations

import asyncio
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))

KEY_NAMES = ["GROQ_API_KEY", "GEMINI_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"]
COMMENTED_KEY = re.compile(r"^\s*#\s*(GROQ_API_KEY|GEMINI_API_KEY|ANTHROPIC_API_KEY|OPENAI_API_KEY)\s*=\s*\S+")


def say(mark: str, text: str) -> None:
    print(f"[{mark}] {text}")


def inspect_env_files() -> None:
    """Look for the mistakes that most often stop a key from being read."""
    # The backend searches backend/app, then backend, then the project folder, and uses the first .env it finds.
    candidates = [BACKEND / "app" / ".env", BACKEND / ".env", ROOT / ".env"]
    found = [path for path in candidates if path.is_file()]
    if not found:
        say("!!", f"No .env file found. Create one here: {ROOT / '.env'}")
        for stray in (ROOT / ".env.txt", BACKEND / ".env.txt"):
            if stray.is_file():
                say("!!", f"Found {stray}. Rename it to exactly '.env' (Notepad added '.txt').")
        return
    env_file = found[0]
    say("ok", f"Using {env_file}")
    if len(found) > 1:
        say("!!", f"There is also {found[1]}; it is ignored. Keep one .env only.")

    raw = env_file.read_bytes()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        say("!!", "This .env is saved as UTF-16, which cannot be read. Open it in Notepad or VS Code "
                  "and save it again with encoding UTF-8.")
        return
    text = raw.decode("utf-8-sig", errors="replace")
    for number, line in enumerate(text.splitlines(), 1):
        match = COMMENTED_KEY.match(line)
        if match:
            say("!!", f"Line {number}: {match.group(1)} still starts with '#', so it is ignored. "
                      "Delete the '#' and the space after it.")
        if re.match(r"^\s*(GROQ|GEMINI|ANTHROPIC|OPENAI)_API_KEY\s*=\s*$", line):
            say("!!", f"Line {number}: the key name is there but the value is empty.")


def explain_failure(error: str, provider: str) -> str:
    lowered = error.lower()
    if "401" in error or "403" in error or "invalid api key" in lowered or "unauthorized" in lowered:
        return f"The {provider} key was rejected. Create a new key and paste it again (no quotes, no spaces)."
    if "no replacement was found" in lowered or "404" in error or "decommissioned" in lowered:
        return ("No usable chat model was found for this key. Open your provider's model list, pick a chat "
                "model id, and set LLM_MODEL=<that id> in .env.")
    if "429" in error:
        return "The provider is rate-limiting you right now. Wait a minute and run this again."
    if "connect" in lowered or "timeout" in lowered or "name or service" in lowered or "getaddrinfo" in lowered:
        return "The provider could not be reached from this machine (network, VPN or firewall)."
    if "no module named" in lowered:
        return "A package is missing. Run: pip install -r requirements.txt  (inside backend, venv active)"
    return "See the error text above."


async def main() -> int:
    print("TradeGuard AI: LLM check\n")
    inspect_env_files()

    from app.agent.llm import LLMClient, LLMError
    from app.config import get_settings

    settings = get_settings()
    present = [name for name in KEY_NAMES if os.environ.get(name, "").strip()]
    say("ok" if present else "!!", f"Keys visible to the backend: {', '.join(present) if present else 'none'}")

    client = LLMClient(settings)
    if not client.enabled:
        if settings.llm_mode == "off":
            say("!!", "LLM_MODE=off in your configuration. Remove that line or set LLM_MODE=selective.")
        elif not present:
            say("!!", "No key is being read, so the agent runs on its rule engine only. Fix the points marked !! above.")
        elif client.provider and not client.model:
            say("!!", "An OpenAI-compatible key needs LLM_PROVIDER=custom and LLM_MODEL=<model id> as well.")
        else:
            say("!!", f"LLM_PROVIDER={settings.llm_provider} does not match the key you set. "
                      "Remove LLM_PROVIDER or set it to the provider whose key you added.")
        print("\nRESULT: LLM is OFF")
        return 1

    configured = client.model
    say("ok", f"Provider {client.provider}, model {configured}, mode {client.mode}")
    started = time.perf_counter()
    try:
        reply = await client.complete_json(
            "You are a connectivity check. Reply with one JSON object only.",
            'Return exactly this JSON: {"ok": true, "risk_score": 10, "confidence": 0.9}',
            max_tokens=200,
        )
    except (LLMError, Exception) as exc:
        message = f"{type(exc).__name__}: {exc}"
        say("!!", f"The test call failed: {message}")
        say("!!", explain_failure(message, str(client.provider)))
        print("\nRESULT: key is read, but the provider call FAILED")
        return 1
    finally:
        await client.aclose()
    say("ok", f"The model answered in {round((time.perf_counter() - started) * 1000)} ms: {reply}")
    if client.model != configured:
        say("!!", f"'{configured}' is not available on your key, so the backend switched to '{client.model}'. "
                  f"It does this by itself every time; to skip the detour add this line to .env:  LLM_MODEL={client.model}")
    print("\nRESULT: LLM is ON and working. Restart the backend so it picks up the same settings.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
