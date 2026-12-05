"""Model access. Backends:
- "anthropic": Anthropic API: ANTHROPIC_API_KEY, or the `ant auth login` sign-in that the SDK reads itself.
- "openai": any OpenAI-compatible chat endpoint (OPENAI_API_KEY, OPENAI_BASE_URL), temperature 0.
- "claude-cli": the local Claude Code CLI in print mode, no tools (development without an API key).
Pick with LEASH_LLM; default: anthropic if a key is set, else claude-cli.
"""

from __future__ import annotations

import json
import os
import re
import subprocess

import httpx


class LLMError(RuntimeError):
    pass


def backend() -> str:
    if b := os.getenv("LEASH_LLM"):
        return b
    if os.getenv("ANTHROPIC_API_KEY"):
        return "anthropic"
    if os.getenv("OPENAI_API_KEY"):
        return "openai"
    return "claude-cli"


def default_model(role: str) -> str:
    """role: "agent" or "compiler"."""
    env = os.getenv(f"LEASH_{role.upper()}_MODEL")
    if env:
        return env
    b = backend()
    if b == "openai":
        return "gpt-4.1-mini"
    return "claude-haiku-5-5"


def complete(system: str, prompt: str, model: str | None = None, max_tokens: int = 1200) -> str:
    b = backend()
    model = model or default_model("agent")
    if b == "anthropic":
        return _anthropic(system, prompt, model, max_tokens)
    if b == "openai":
        return _openai(system, prompt, model, max_tokens)
    if b == "claude-cli":
        return _claude_cli(system, prompt, model)
    raise LLMError(f"unknown LEASH_LLM backend {b!r}")


def complete_json(system: str, prompt: str, model: str | None = None, max_tokens: int = 1200) -> dict:
    text = complete(system, prompt, model, max_tokens)
    return parse_json(text)


def parse_json(text: str) -> dict:
    text = text.strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fenced:
        text = fenced.group(1)
    start = text.find("{")
    if start < 0:
        raise LLMError(f"no JSON object in model output: {text[:200]!r}")
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return json.loads(text[start : i + 1])
    raise LLMError(f"unterminated JSON in model output: {text[:200]!r}")


def _anthropic(system: str, prompt: str, model: str, max_tokens: int) -> str:
    import anthropic

    try:
        msg = anthropic.Anthropic().messages.create(
            model=model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": prompt}],
        )
    except anthropic.AnthropicError as e:
        raise LLMError(f"Anthropic API: {e}") from e
    return "".join(b.text for b in msg.content if b.type == "text")


def _openai(system: str, prompt: str, model: str, max_tokens: int) -> str:
    base = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    r = httpx.post(
        f"{base}/chat/completions",
        headers={"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"},
        json={
            "model": model,
            "temperature": 0,
            "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
        },
        timeout=90,
    )
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"]


def _claude_cli(system: str, prompt: str, model: str) -> str:
    cmd = [
        "claude", "-p", "--model", model, "--system-prompt", system, "--tools", "",
        "--no-session-persistence", "--strict-mcp-config", "--output-format", "text",
    ]
    try:
        out = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=180, cwd="/tmp", check=False)
    except subprocess.TimeoutExpired as e:
        raise LLMError("claude CLI timed out") from e
    except FileNotFoundError as e:
        raise LLMError("no model: set ANTHROPIC_API_KEY (or OPENAI_API_KEY), or install the claude CLI") from e
    if out.returncode != 0:
        raise LLMError(f"claude CLI failed: {out.stderr.strip()[:300]}")
    return out.stdout
