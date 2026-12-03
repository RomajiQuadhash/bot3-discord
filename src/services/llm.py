"""Text-generation backends. Local llama.cpp is the default."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Protocol
from urllib.parse import urlsplit

import aiohttp

Message = dict[str, str]


@dataclass
class GenParams:
    max_tokens: int = 300
    temperature: float = 0.9
    top_p: float = 0.95
    min_p: float = 0.05
    repeat_penalty: float = 1.08
    stop: list[str] = field(default_factory=list)
    # Fixed seed for repeatable comparisons; None lets the server pick.
    seed: int | None = None
    # When set, the reply is constrained to JSON matching this schema.
    json_schema: dict | None = None


@dataclass
class GenResult:
    text: str
    seconds: float
    prompt_tokens: int
    completion_tokens: int
    finish_reason: str
    backend: str
    model: str
    # Filled in when the backend reports its own timings.
    prompt_seconds: float | None = None
    prompt_tokens_read: int | None = None  # prompt tokens not served from cache
    tokens_per_second: float | None = None

    @property
    def truncated(self) -> bool:
        return self.finish_reason == "length"


class Pace:
    """Learns how fast the backend reads and writes, to budget each reply.

    Reading matters as much as writing on slow hardware: the server caches the
    previous prompt, so a reply in the same scene only reads what is new, while
    the first reply after a change of scene reads everything.

    llama-server also keeps the prompts before the last one (its --cache-ram
    store) and goes back to whichever a new request continues. A scene the
    bot writes both sides of alternates between two prompts, and each is
    picked up where it was left, so the last few prompts are remembered here
    and not only the latest.
    """

    REMEMBERED = 4

    def __init__(self) -> None:
        self.write_tps: float | None = None
        self.read_tps: float | None = None
        self.chars_per_token = 3.5
        self._cached_prompts: list[str] = []

    @staticmethod
    def _flatten(messages: list[Message]) -> str:
        return "\n".join(m["content"] for m in messages)

    @staticmethod
    def _blend(old: float | None, new: float) -> float:
        return new if old is None else 0.7 * old + 0.3 * new

    def budget_tokens(self, messages: list[Message], max_seconds: float) -> int | None:
        """Tokens that can be written within max_seconds, after reading this prompt."""
        if not self.write_tps:
            return None
        text = self._flatten(messages)
        shared = 0
        for cached in self._cached_prompts:
            same = 0
            for a, b in zip(text, cached):
                if a != b:
                    break
                same += 1
            shared = max(shared, same)
        unread_tokens = (len(text) - shared) / self.chars_per_token
        read_seconds = unread_tokens / self.read_tps if self.read_tps else 6.0
        return max(int(self.write_tps * (max_seconds - read_seconds - 1.0)), 0)

    def record(self, messages: list[Message], result: GenResult) -> None:
        text = self._flatten(messages)
        # A prompt this one continues is replaced by it, as it is on the server.
        kept = [cached for cached in self._cached_prompts if not text.startswith(cached)]
        self._cached_prompts = [*kept, text][-self.REMEMBERED:]
        if result.prompt_tokens:
            self.chars_per_token = len(text) / result.prompt_tokens
        if result.tokens_per_second and result.completion_tokens >= 16:
            self.write_tps = self._blend(self.write_tps, result.tokens_per_second)
        if result.prompt_seconds and (result.prompt_tokens_read or 0) >= 50:
            self.read_tps = self._blend(
                self.read_tps, result.prompt_tokens_read / result.prompt_seconds
            )


def in_the_clear(url: str) -> bool:
    """Whether what is sent to this address crosses a network unencrypted."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    here = host in ("localhost", "::1") or host.startswith("127.")
    return parts.scheme != "https" and not here


class ChatBackend(Protocol):
    name: str
    pace: "Pace"

    async def chat(self, messages: list[Message], params: GenParams) -> GenResult: ...

    async def aclose(self) -> None: ...


class BackendError(RuntimeError):
    pass


class LlamaCppBackend:
    """Talks to a llama-server on this machine over its chat-completions route."""

    name = "local"

    def __init__(self, base_url: str, model: str = "local", timeout: float = 600.0, api_key: str = "") -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        # Only a server started with --api-key asks for one.
        self._headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        self._session: aiohttp.ClientSession | None = None
        self.pace = Pace()

    async def chat(self, messages: list[Message], params: GenParams) -> GenResult:
        if self._session is None:
            self._session = aiohttp.ClientSession(timeout=self._timeout, headers=self._headers)
        body = {
            "messages": messages,
            "max_tokens": params.max_tokens,
            "temperature": params.temperature,
            "top_p": params.top_p,
            "min_p": params.min_p,
            "repeat_penalty": params.repeat_penalty,
            # Reuse the evaluated prefix between turns of the same scene.
            "cache_prompt": True,
        }
        if params.stop:
            body["stop"] = params.stop
        if params.seed is not None:
            body["seed"] = params.seed
        if params.json_schema is not None:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "reply", "schema": params.json_schema, "strict": True},
            }

        started = time.monotonic()
        async with self._session.post(f"{self.base_url}/v1/chat/completions", json=body) as resp:
            if resp.status != 200:
                raise BackendError(f"llama-server returned {resp.status}: {(await resp.text())[:500]}")
            data = await resp.json()
        seconds = time.monotonic() - started

        choice = data["choices"][0]
        usage = data.get("usage", {})
        timings = data.get("timings", {})
        result = GenResult(
            text=(choice["message"].get("content") or "").strip(),
            seconds=seconds,
            prompt_tokens=usage.get("prompt_tokens", 0),
            completion_tokens=usage.get("completion_tokens", 0),
            finish_reason=choice.get("finish_reason") or "",
            backend=self.name,
            model=self.model,
            prompt_seconds=timings["prompt_ms"] / 1000 if "prompt_ms" in timings else None,
            prompt_tokens_read=timings.get("prompt_n"),
            tokens_per_second=timings.get("predicted_per_second"),
        )
        self.pace.record(messages, result)
        return result

    async def aclose(self) -> None:
        if self._session:
            await self._session.close()
            self._session = None


class DeepSeekBackend:
    """Opt-in hosted fallback. Everything in the prompt is sent to DeepSeek's API."""

    name = "deepseek"

    def __init__(self, api_key: str, model: str, base_url: str, timeout: float = 120.0) -> None:
        self.model = model
        self.base_url = base_url.rstrip("/")
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        self._session: aiohttp.ClientSession | None = None
        self.pace = Pace()

    async def chat(self, messages: list[Message], params: GenParams) -> GenResult:
        if self._session is None:
            self._session = aiohttp.ClientSession(timeout=self._timeout, headers=self._headers)
        body = {
            "model": self.model,
            "messages": messages,
            "max_tokens": params.max_tokens,
            "temperature": params.temperature,
            "top_p": params.top_p,
        }
        if params.stop:
            body["stop"] = params.stop
        if params.json_schema is not None:
            # No schema enforcement here; the prompt itself asks for the JSON shape.
            body["response_format"] = {"type": "json_object"}

        started = time.monotonic()
        async with self._session.post(f"{self.base_url}/chat/completions", json=body) as resp:
            if resp.status != 200:
                raise BackendError(f"DeepSeek returned {resp.status}: {(await resp.text())[:500]}")
            data = await resp.json()
        seconds = time.monotonic() - started

        choice = data["choices"][0]
        usage = data.get("usage", {})
        completion_tokens = usage.get("completion_tokens", 0)
        result = GenResult(
            text=(choice["message"].get("content") or "").strip(),
            seconds=seconds,
            prompt_tokens=usage.get("prompt_tokens", 0),
            completion_tokens=completion_tokens,
            finish_reason=choice.get("finish_reason") or "",
            backend=self.name,
            model=self.model,
            tokens_per_second=completion_tokens / seconds if seconds > 0 else None,
        )
        self.pace.record(messages, result)
        return result

    async def aclose(self) -> None:
        if self._session:
            await self._session.close()
            self._session = None
