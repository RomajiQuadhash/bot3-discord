"""Text-generation backends. Local llama.cpp is the default."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Protocol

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
    tokens_per_second: float | None = None

    @property
    def truncated(self) -> bool:
        return self.finish_reason == "length"


class ChatBackend(Protocol):
    name: str

    async def chat(self, messages: list[Message], params: GenParams) -> GenResult: ...

    async def aclose(self) -> None: ...


class BackendError(RuntimeError):
    pass


class LlamaCppBackend:
    """Talks to a llama-server on this machine over its chat-completions route."""

    name = "local"

    def __init__(self, base_url: str, model: str = "local", timeout: float = 600.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        self._session: aiohttp.ClientSession | None = None

    async def chat(self, messages: list[Message], params: GenParams) -> GenResult:
        if self._session is None:
            self._session = aiohttp.ClientSession(timeout=self._timeout)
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

        started = time.monotonic()
        async with self._session.post(f"{self.base_url}/v1/chat/completions", json=body) as resp:
            if resp.status != 200:
                raise BackendError(f"llama-server returned {resp.status}: {(await resp.text())[:500]}")
            data = await resp.json()
        seconds = time.monotonic() - started

        choice = data["choices"][0]
        usage = data.get("usage", {})
        timings = data.get("timings", {})
        return GenResult(
            text=(choice["message"].get("content") or "").strip(),
            seconds=seconds,
            prompt_tokens=usage.get("prompt_tokens", 0),
            completion_tokens=usage.get("completion_tokens", 0),
            finish_reason=choice.get("finish_reason") or "",
            backend=self.name,
            model=self.model,
            prompt_seconds=timings["prompt_ms"] / 1000 if "prompt_ms" in timings else None,
            tokens_per_second=timings.get("predicted_per_second"),
        )

    async def aclose(self) -> None:
        if self._session:
            await self._session.close()
            self._session = None
