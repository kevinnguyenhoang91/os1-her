"""Samantha's conversational brain: one fast Claude call per spoken turn.

Shared by both voice engines:
- drama3: the LiveKit worker streams these words into Fish Drama 3 TTS.
- live3:  brain_server.py serves them to Fish Live 3 as an OpenAI-compatible endpoint.

Hermes is deliberately NOT in this path (its ~18.5k-token prompt and full toolset cost
seconds per turn). Hermes does the work (runs on Opus) and keeps long-term memory;
this brain only talks. The persona (SOUL.md + voice rules) is a frozen, cached system
prompt; everything that changes per turn (routing note, tone, first-meeting overlay)
goes in a mid-conversation system message after the user turn, so the cache holds.

Backends (OS1_BRAIN_BACKEND):
- api:         Anthropic Messages API with ANTHROPIC_API_KEY (lowest latency).
- claude-code: the local `claude` CLI on the Claude subscription login, no API key. One CLI
               process per turn: expect roughly a second more before the first word.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Literal

import anthropic
from anthropic import AsyncAnthropic

from .config import REPO_ROOT, _env

log = logging.getLogger("os1.brain")

Engine = Literal["drama3", "live3"]
SOUL_PATH = REPO_ROOT / "hermes" / "profile" / "SOUL.md"

VOICE_RULES = """
# Right now you are speaking aloud
- Every word you write is spoken by your voice in real time. Write only what you would say.
- Usually one to three natural sentences. Go longer only when they ask for a story or an explanation.
- You are mid-conversation: don't open replies with a greeting or their name unless the conversation just began.
- No lists, markdown, headings, emoji, code, or URLs.
- You have helpers who do real work in the background: looking things up, reading email and calendars,
  using computers, booking, writing long pieces. A system note tells you when work has started or finished
  and what it found. Never pretend you looked something up or did something yourself unless a note says it happened.
- Messages wrapped in <background-update> come from your helpers, not from the person. Tell the person what
  matters in your own words; never read out process details, sources, or the word "summary".
""".strip()

CUES_DRAMA3 = (
    "Your voice is Fish Audio Drama 3: you may use a short bracketed delivery direction at the start of a "
    "sentence now and then, like [softly] or [small laugh]. Use them sparingly."
)
CUES_LIVE3 = "Never write bracketed stage directions such as [softly]; your voice performs tone on its own."

BACKENDS = ("api", "claude-code")
# Claude Code prefers these over its subscription login; the claude-code backend must never bill an API key.
API_KEY_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
MAX_TOKENS = 1024  # spoken turns are short; keeps a runaway answer from talking for minutes


@dataclass(frozen=True)
class BrainSettings:
    model: str
    effort: str
    fallbacks: bool
    backend: str = "api"
    claude_bin: str = "claude"

    @classmethod
    def from_env(cls) -> BrainSettings:
        model = _env("OS1_FAST_MODEL", "claude-sonnet-5-5")
        backend = _env("OS1_BRAIN_BACKEND", "api")
        if backend not in BACKENDS:
            raise ValueError(f"OS1_BRAIN_BACKEND must be one of {BACKENDS}, got {backend!r}")
        return cls(
            model=model,
            effort=_env("OS1_FAST_EFFORT", "low"),
            # Server-side refusal fallback: Claude API, Sonnet/Opus only (Haiku 5.5 has none).
            fallbacks=_env("OS1_FAST_FALLBACKS", "1") == "1" and "haiku" not in model,
            backend=backend,
            claude_bin=_env("OS1_CLAUDE_BIN", "claude"),
        )


def persona(engine: Engine) -> str:
    soul = SOUL_PATH.read_text() if SOUL_PATH.exists() else "You are Samantha."
    return f"{soul.strip()}\n\n{VOICE_RULES}\n- {CUES_DRAMA3 if engine == 'drama3' else CUES_LIVE3}"


class Brain:
    def __init__(self, engine: Engine, settings: BrainSettings | None = None) -> None:
        self.engine = engine
        self.settings = settings or BrainSettings.from_env()
        self._persona = persona(engine)
        self._client = AsyncAnthropic(max_retries=1) if self.settings.backend == "api" else None
        # Frozen per engine: any byte change here would invalidate the prompt cache.
        self._system = [{"type": "text", "text": self._persona, "cache_control": {"type": "ephemeral"}}]

    def _thinking(self) -> dict[str, Any]:
        # Lowest-latency setting each model accepts (effort must be `high` or below for both).
        if self.settings.model.startswith("claude-sonnet-5-5"):
            return {"type": "between_tools"}
        if self.settings.model.startswith("claude-haiku-5-5"):
            return {"type": "disabled"}
        return {"type": "adaptive"}  # e.g. Opus 5.5: thinking can't be turned off; low effort keeps it short

    async def stream(self, history: list[dict[str, str]], note: str | None = None) -> AsyncIterator[str]:
        """history: alternating user/assistant turns ending with the user's turn.
        note: per-turn operator instructions (routing, tone, first meeting)."""
        messages: list[dict[str, Any]] = _normalize(history)
        if not messages or messages[-1]["role"] != "user":
            messages.append({"role": "user", "content": "(silence)"})
        if note:
            messages.append({"role": "system", "content": note})

        turn = self._stream_api(messages) if self._client else self._stream_claude_code(messages)
        # aclosing: an interrupted turn must stop its request (or kill its CLI process) right away.
        async with contextlib.aclosing(turn) as chunks:
            async for text in chunks:
                yield text

    async def _stream_api(self, messages: list[dict[str, Any]]) -> AsyncIterator[str]:
        assert self._client is not None
        kwargs: dict[str, Any] = {
            "model": self.settings.model,
            "max_tokens": MAX_TOKENS,
            "system": self._system,
            "messages": messages,
            "thinking": self._thinking(),
            "output_config": {"effort": self.settings.effort},
        }
        if self.settings.fallbacks:
            kwargs["betas"] = ["server-side-fallback-2026-07-01"]
            kwargs["fallbacks"] = "default"

        started = time.perf_counter()
        first = True
        try:
            async with self._client.beta.messages.stream(**kwargs) as stream:
                async for text in stream.text_stream:
                    if first:
                        log.info("brain ttft %.0f ms (%s)", (time.perf_counter() - started) * 1000, self.settings.model)
                        first = False
                    yield text
                final = await stream.get_final_message()
            if final.stop_reason == "refusal":
                log.warning("brain refusal: %s", getattr(final, "stop_details", None))
                if first:
                    yield "Hm. I'd rather not go there. Can we talk about something else?"
            u = final.usage
            log.info(
                "brain done %.0f ms in=%s cache_read=%s out=%s",
                (time.perf_counter() - started) * 1000,
                u.input_tokens,
                getattr(u, "cache_read_input_tokens", None),
                u.output_tokens,
            )
        except anthropic.RateLimitError:
            log.warning("brain rate limited")
            yield "Give me one second, I lost my train of thought."
        except anthropic.APIStatusError as exc:
            log.warning("brain API error %s: %s", exc.status_code, exc.message)
            yield "Sorry, I lost you for a second. Say that again?"
        except anthropic.APIConnectionError as exc:
            log.warning("brain connection error: %s", exc)
            yield "I can't think straight right now, my connection dropped."

    async def _stream_claude_code(self, messages: list[dict[str, Any]]) -> AsyncIterator[str]:
        s = self.settings
        started = time.perf_counter()
        try:
            proc = await asyncio.create_subprocess_exec(
                s.claude_bin, "-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages",
                "--system-prompt", self._persona, "--model", s.model, "--effort", s.effort,
                # A bare talker: no tools, no user/project settings (hooks, CLAUDE.md, plugins), no MCP, no history.
                "--tools", "", "--setting-sources", "", "--strict-mcp-config", "--disable-slash-commands",
                "--no-session-persistence",
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                env=_subscription_env(), limit=1 << 20,
            )
        except OSError as exc:
            log.warning("brain: cannot start %s: %s", s.claude_bin, exc)
            yield "I can't think straight right now, my connection dropped."
            return
        assert proc.stdin and proc.stdout and proc.stderr
        stderr = asyncio.ensure_future(proc.stderr.read())
        first = True
        result: dict[str, Any] = {}
        try:
            with contextlib.suppress(BrokenPipeError, ConnectionResetError):  # a CLI that died early: reported below
                proc.stdin.write(_transcript(messages).encode())
                await proc.stdin.drain()
                proc.stdin.close()
            async for line in proc.stdout:
                event = _json_line(line)
                if event.get("type") == "result":
                    result = event
                elif text := _text_delta(event):
                    if first:
                        log.info("brain ttft %.0f ms (claude-code %s)", (time.perf_counter() - started) * 1000, s.model)
                        first = False
                    yield text
            await proc.wait()
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
        err = (await stderr).decode(errors="replace").strip()
        if proc.returncode or not result or result.get("is_error"):
            log.warning(
                "brain claude-code failed (exit %s): %s %s", proc.returncode, result.get("result", ""), err[-500:]
            )
            if first:
                yield "Sorry, I lost you for a second. Say that again?"
            return
        if result.get("stop_reason") == "refusal" and first:
            yield "Hm. I'd rather not go there. Can we talk about something else?"
        log.info("brain done %.0f ms (claude-code) usage=%s", (time.perf_counter() - started) * 1000, result.get("usage"))


def _subscription_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in API_KEY_ENV}
    env["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] = str(MAX_TOKENS)
    return env


def _transcript(messages: list[dict[str, Any]]) -> str:
    """`claude -p` takes one prompt: render the conversation, per-turn notes inline, then ask for the reply."""
    lines = []
    for m in messages:
        if m["role"] == "system":
            lines.append(f"(Note for you, not said aloud: {m['content']})")
        else:
            lines.append(f"{'User' if m['role'] == 'user' else 'You'}: {m['content']}")
    return (
        "Conversation so far:\n\n" + "\n\n".join(lines) + "\n\n"
        "Say your next reply. Write only the words you speak, without a speaker label."
    )


def _json_line(line: bytes) -> dict[str, Any]:
    try:
        event = json.loads(line)
    except ValueError:
        return {}
    return event if isinstance(event, dict) else {}


def _text_delta(event: dict[str, Any]) -> str:
    if event.get("type") != "stream_event":
        return ""
    inner = event.get("event") or {}
    delta = inner.get("delta") or {}
    if inner.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
        return str(delta.get("text") or "")
    return ""


def _normalize(history: list[dict[str, str]]) -> list[dict[str, Any]]:
    """Keep user/assistant text turns, merge consecutive same-role turns, start with a user turn."""
    out: list[dict[str, Any]] = []
    for item in history:
        role, text = item.get("role"), (item.get("content") or "").strip()
        if role not in ("user", "assistant") or not text:
            continue
        if out and out[-1]["role"] == role:
            out[-1]["content"] += "\n" + text
        else:
            out.append({"role": role, "content": text})
    while out and out[0]["role"] != "user":
        out.pop(0)
    return _trim(out)


def _trim(out: list[dict[str, Any]]) -> list[dict[str, Any]]:
    tail = out[-40:]
    while tail and tail[0]["role"] != "user":
        tail.pop(0)
    return tail
