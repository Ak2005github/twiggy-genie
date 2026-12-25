"""A thin wrapper over one OpenAI-compatible chat endpoint."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field

from openai import AsyncOpenAI, BadRequestError, RateLimitError

from ..config import get_settings

# Per-minute limits clear within a minute. A longer wait means the daily limit is used up.
LONGEST_WAIT = 65


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str  # JSON text exactly as the model wrote it, so it may be invalid


@dataclass
class Completion:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0


class LLM:
    """`on_wait` is told how many seconds a rate limit is about to cost, so a UI can say so."""

    def __init__(
        self,
        client: AsyncOpenAI | None = None,
        model: str | None = None,
        on_wait: Callable[[float], None] = lambda seconds: None,
    ):
        s = get_settings()
        if client is None:
            if s.groq_api_key is None or not s.groq_api_key.get_secret_value():
                raise RuntimeError("Set GROQ_API_KEY in the .env file at the root of the repo.")
            client = AsyncOpenAI(
                api_key=s.groq_api_key.get_secret_value(),
                base_url=s.llm_base_url,
                max_retries=0,  # retries happen in _send, where they can be reported
                timeout=60,
            )
        self.client = client
        self.model = model or s.llm_model
        self.on_wait = on_wait
        self.requests_left_today: str | None = None

    async def complete(self, messages: list[dict], tools: list[dict]) -> Completion:
        params: dict = {"model": self.model, "messages": messages, "temperature": 0.2}
        if tools:
            params["tools"] = tools
        if "gpt-oss" in self.model:
            # Picking a filter does not need long thinking, and thinking spends the token limit.
            params["reasoning_effort"] = "low"
        try:
            res = await self._send(params)
        except BadRequestError as exc:
            # Groq answers 400 when the model writes a malformed tool call. A second try
            # usually works. Any other 400 is our own mistake and should be seen.
            if exc.code != "tool_use_failed":
                raise
            res = await self._send(params)

        message = res.choices[0].message
        return Completion(
            text=(message.content or "").strip(),
            tool_calls=[
                ToolCall(c.id, c.function.name, c.function.arguments)
                for c in message.tool_calls or []
            ],
            input_tokens=res.usage.prompt_tokens if res.usage else 0,
            output_tokens=res.usage.completion_tokens if res.usage else 0,
        )

    async def _send(self, params: dict):
        for attempt in range(4):
            try:
                raw = await self.client.chat.completions.with_raw_response.create(**params)
            except RateLimitError as exc:
                wait = _retry_after(exc)
                if attempt == 3 or wait > LONGEST_WAIT:
                    raise
                self.on_wait(wait)
                await asyncio.sleep(wait)
            else:
                self.requests_left_today = raw.headers.get("x-ratelimit-remaining-requests")
                return raw.parse()


def _retry_after(exc: RateLimitError) -> float:
    try:
        return float(exc.response.headers.get("retry-after", ""))
    except ValueError:
        return 5.0
