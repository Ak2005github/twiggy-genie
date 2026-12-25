"""A thin wrapper over one OpenAI-compatible chat endpoint."""

from dataclasses import dataclass, field

from openai import AsyncOpenAI, BadRequestError

from ..config import get_settings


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
    def __init__(self, client: AsyncOpenAI | None = None, model: str | None = None):
        s = get_settings()
        if client is None:
            if s.groq_api_key is None or not s.groq_api_key.get_secret_value():
                raise RuntimeError("Set GROQ_API_KEY in the .env file at the root of the repo.")
            client = AsyncOpenAI(
                api_key=s.groq_api_key.get_secret_value(),
                base_url=s.llm_base_url,
                max_retries=3,  # waits as long as the provider's retry-after header says
                timeout=60,
            )
        self.client = client
        self.model = model or s.llm_model

    async def complete(self, messages: list[dict], tools: list[dict]) -> Completion:
        params: dict = {"model": self.model, "messages": messages, "temperature": 0.2}
        if tools:
            params["tools"] = tools
        if "gpt-oss" in self.model:
            # Picking a filter does not need long thinking, and thinking spends the token limit.
            params["reasoning_effort"] = "low"
        try:
            res = await self.client.chat.completions.create(**params)
        except BadRequestError as exc:
            # Groq answers 400 when the model writes a malformed tool call. A second try
            # usually works. Any other 400 is our own mistake and should be seen.
            if exc.code != "tool_use_failed":
                raise
            res = await self.client.chat.completions.create(**params)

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
