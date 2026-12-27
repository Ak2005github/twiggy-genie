"""A thin wrapper over one OpenAI-compatible chat endpoint, with model fallback."""

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field

from openai import (
    APIConnectionError,
    APIError,
    APIStatusError,
    AsyncOpenAI,
    BadRequestError,
    RateLimitError,
)
from pydantic import SecretStr

from ..config import get_settings

# Per-minute limits clear within a minute. A longer wait means the daily limit is used up.
LONGEST_WAIT = 65
MAX_TRIES = 3
BROKEN_FOR = 3600.0

# What Google documents for a tool call that has no signature, such as one made by another model.
NO_SIGNATURE = {"google": {"thought_signature": "skip_thought_signature_validator"}}

log = logging.getLogger(__name__)


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str  # JSON text exactly as the model wrote it, so it may be invalid
    extra: dict | None = None  # Gemini's signature, which it wants back with the call


@dataclass
class Completion:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    model: str = ""


class LLM:
    """Streams one answer at a time.

    Rate limits are per model, so when the first model is limited the next one answers instead
    of making the user wait. `on_wait` hears about a wait only when every model is limited.
    """

    def __init__(
        self,
        client: AsyncOpenAI | None = None,
        models: list[str] | None = None,
        on_wait: Callable[[float], None] = lambda seconds: None,
    ):
        if client is not None:
            self._clients = dict.fromkeys(models or [], client)
        else:
            self._clients = _configured_clients(models)
        self.models = list(self._clients)
        self.on_wait = on_wait
        self.waited = 0.0
        self.requests_left_today: str | None = None
        self._free_at = dict.fromkeys(self.models, 0.0)
        self._broken: set[str] = set()

    async def stream(
        self, messages: list[dict], tools: list[dict]
    ) -> AsyncIterator[str | Completion]:
        """Yield pieces of text as they arrive, then the finished Completion."""
        params: dict = {
            "messages": messages,
            "temperature": 0.2,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if tools:
            params["tools"] = tools
        for attempt in range(MAX_TRIES):
            try:
                async for piece in self._read(params):
                    yield piece
                return
            except APIError as exc:
                if attempt == MAX_TRIES - 1 or not _is_malformed_call(exc):
                    raise

    async def _read(self, params: dict) -> AsyncIterator[str | Completion]:
        chunks, model = await self._open(params)
        text: list[str] = []
        calls: list[ToolCall] = []
        at: dict[int, ToolCall] = {}  # the call each index is currently writing
        usage = None
        async for chunk in chunks:
            usage = chunk.usage or usage
            for choice in chunk.choices:
                if choice.delta.content:
                    text.append(choice.delta.content)
                    yield choice.delta.content
                for part in choice.delta.tool_calls or []:
                    index = part.index or 0
                    call = at.get(index)
                    # Gemini may give several calls the same index. A new id means a new call.
                    if call is None or (part.id and call.id and part.id != call.id):
                        call = at[index] = ToolCall("", "", "")
                        calls.append(call)
                    call.id = part.id or call.id
                    call.extra = (part.model_extra or {}).get("extra_content") or call.extra
                    if part.function:
                        call.name += part.function.name or ""
                        call.arguments += part.function.arguments or ""
        yield Completion(
            text="".join(text).strip(),
            tool_calls=calls,
            input_tokens=usage.prompt_tokens if usage else 0,
            output_tokens=usage.completion_tokens if usage else 0,
            model=model,
        )

    async def _open(self, params: dict):
        """Start a stream on the first model that is not rate limited."""
        waits = 0
        while True:
            model = min(self.models, key=lambda m: max(self._free_at[m], time.monotonic()))
            wait = self._free_at[model] - time.monotonic()
            if wait > 0:
                self.on_wait(wait)
                self.waited += wait
                waits += 1
                await asyncio.sleep(wait)
            try:
                client = self._clients[model]
                raw = await client.chat.completions.with_raw_response.create(
                    model=model, **_adapt(params, model)
                )
            except RateLimitError as exc:
                self._free_at[model] = time.monotonic() + _retry_after(exc)
                soonest = min(self._free_at.values()) - time.monotonic()
                if soonest > LONGEST_WAIT or waits >= 3:
                    raise
            except (APIConnectionError, APIStatusError) as exc:
                # A bad key, a retired model or an outage at one provider. A 400 is about the
                # request itself, and stream() decides whether to try that again.
                others = [m for m in self.models if m != model and m not in self._broken]
                if isinstance(exc, BadRequestError) or not others:
                    raise
                log.warning("%s failed, trying the next model: %s", model, exc)
                self._broken.add(model)
                self._free_at[model] = time.monotonic() + BROKEN_FOR
            else:
                self.requests_left_today = raw.headers.get("x-ratelimit-remaining-requests")
                return raw.parse(), model


def _adapt(params: dict, model: str) -> dict:
    """The same request in the dialect of this model's provider."""
    gemini = "gemini" in model
    out = params | {"messages": [_message(m, gemini) for m in params["messages"]]}
    if gemini:
        if "tools" in params:
            out["tools"] = [_plain_tool(t) for t in params["tools"]]
        out["reasoning_effort"] = "low"
    # Picking a filter does not need long thinking, and thinking spends the token quota.
    elif "gpt-oss" in model:
        out["reasoning_effort"] = "low"
    elif "qwen" in model:  # otherwise its thinking appears in the reply, in <think> tags
        out["reasoning_effort"] = "none"
    return out


def _message(message: dict, gemini: bool) -> dict:
    """Gemini refuses a tool call without its signature, and Groq refuses one with it."""
    if not message.get("tool_calls"):
        return message
    calls = [{k: v for k, v in c.items() if k != "extra_content"} for c in message["tool_calls"]]
    if gemini:
        for i, original in enumerate(message["tool_calls"]):
            extra = original.get("extra_content") or (NO_SIGNATURE if i == 0 else None)
            if extra:
                calls[i]["extra_content"] = extra
    return message | {"tool_calls": calls}


def _plain_tool(tool: dict) -> dict:
    """Gemini knows a smaller JSON schema: one type per property and no null."""
    function = tool["function"]
    properties = {name: _plain(prop) for name, prop in function["parameters"]["properties"].items()}
    parameters = function["parameters"] | {"properties": properties}
    return tool | {"function": function | {"parameters": parameters}}


def _plain(prop: dict) -> dict:
    out = {k: v for k, v in prop.items() if k in ("type", "description", "enum", "items")}
    if isinstance(out.get("type"), list):
        out["type"] = next(t for t in out["type"] if t != "null")
    if "enum" in out:
        out["enum"] = [v for v in out["enum"] if v is not None]
    return out


def _split(names: str) -> list[str]:
    return [name.strip() for name in names.split(",") if name.strip()]


def _configured_clients(models: list[str] | None) -> dict[str, AsyncOpenAI]:
    """Each model with the client of its provider, in order of preference."""
    s = get_settings()

    def client(key: SecretStr, url: str) -> AsyncOpenAI:
        # No retries in the client: they happen in _open, where they can be reported.
        return AsyncOpenAI(api_key=key.get_secret_value(), base_url=url, max_retries=0, timeout=60)

    if s.groq_api_key is None or not s.groq_api_key.get_secret_value():
        raise RuntimeError("Set GROQ_API_KEY in the .env file at the root of the repo.")
    main = client(s.groq_api_key, s.llm_base_url)
    if models:
        return dict.fromkeys(models, main)
    clients = dict.fromkeys(_split(s.llm_models), main)
    if s.backup_llm_api_key and s.backup_llm_api_key.get_secret_value():
        backup = client(s.backup_llm_api_key, s.backup_llm_base_url)
        clients |= dict.fromkeys(_split(s.backup_llm_models), backup)
    return clients


def _is_malformed_call(exc: APIError) -> bool:
    """Groq refuses a tool call the model wrote badly. Asking again usually works.

    It says so with a 400 before the stream starts, or with an error inside the stream. Any
    other error is not ours to hide.
    """
    if isinstance(exc, RateLimitError):
        return False
    return exc.code == "tool_use_failed" or "parse tool call" in str(exc).lower()


def _retry_after(exc: RateLimitError) -> float:
    try:
        return float(exc.response.headers.get("retry-after", ""))
    except ValueError:
        return 5.0
