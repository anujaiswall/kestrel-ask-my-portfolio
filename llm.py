"""Thin client for any OpenAI-compatible chat API (Groq by default).

The only file that knows about the provider. Returns the model's message together with
latency, token counts and estimated cost, which the eval harness reports per question.
"""
import os
import time
from dataclasses import dataclass

from dotenv import load_dotenv
from openai import APIConnectionError, BadRequestError, InternalServerError, OpenAI, RateLimitError

load_dotenv()

DEFAULT_MODEL = os.environ.get("LLM_MODEL", "openai/gpt-oss-120b")
REASONING_EFFORT = os.environ.get("LLM_REASONING_EFFORT")  # optional: low / medium / high
MAX_RETRIES = 6

# USD per 1M tokens (input, output) at Groq's paid list prices; check groq.com/pricing.
# The free tier costs nothing, so the eval reports cost at these list prices instead.
PRICES = {
    "openai/gpt-oss-120b": (0.15, 0.60),
    "openai/gpt-oss-20b": (0.075, 0.30),
}

# max_retries=0: we retry ourselves, so that time spent waiting on rate limits
# is not counted as model latency.
_client = OpenAI(
    api_key=os.environ.get("LLM_API_KEY"),
    base_url=os.environ.get("LLM_BASE_URL", "https://api.groq.com/openai/v1"),
    max_retries=0,
)


class GenerationError(Exception):
    """The provider rejected the model's own output (e.g. a malformed tool call), not our request."""


@dataclass
class Reply:
    message: object          # the assistant message (content and/or tool_calls)
    model: str
    latency_s: float         # time of the successful call only
    waited_s: float          # time spent backing off after 429s / server errors
    input_tokens: int
    output_tokens: int
    cost_usd: float | None   # None if the model has no entry in PRICES


def chat(messages, tools=None, model=None,tool_choice=None) -> Reply:
    model = model or DEFAULT_MODEL
    kwargs = {"model": model, "messages": messages, "temperature": 0}
    if tools:
        kwargs["tools"] = tools
    if tool_choice:
        kwargs["tool_choice"] = tool_choice
    if REASONING_EFFORT:
        kwargs["reasoning_effort"] = REASONING_EFFORT

    waited = 0.0
    for attempt in range(MAX_RETRIES + 1):
        start = time.perf_counter()
        try:
            response = _client.chat.completions.create(**kwargs)
            break
        except BadRequestError as err:
            if any(s in str(err) for s in ("failed_generation", "Parsing failed", "did not call a tool")):
                raise GenerationError(str(err)) from err
            raise
        except (RateLimitError, APIConnectionError, InternalServerError) as err:
            if attempt == MAX_RETRIES:
                raise
            delay = _retry_after(err) or min(2 ** attempt, 30)
            time.sleep(delay)
            waited += delay
    latency = time.perf_counter() - start

    usage = response.usage
    price = PRICES.get(model)
    cost = None
    if price:
        cost = (usage.prompt_tokens * price[0] + usage.completion_tokens * price[1]) / 1_000_000
    return Reply(
        message=response.choices[0].message,
        model=model,
        latency_s=latency,
        waited_s=waited,
        input_tokens=usage.prompt_tokens,
        output_tokens=usage.completion_tokens,
        cost_usd=cost,
    )


def _retry_after(err) -> float | None:
    """Seconds the server asked us to wait, if it said."""
    response = getattr(err, "response", None)
    value = response.headers.get("retry-after") if response is not None else None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


if __name__ == "__main__":
    # Smoke test: python llm.py
    reply = chat([{"role": "user", "content": "Reply with the single word: ready"}])
    print(f"{reply.model}: {reply.message.content!r}")
    print(f"latency {reply.latency_s:.2f}s, waited {reply.waited_s:.1f}s, "
          f"tokens {reply.input_tokens}/{reply.output_tokens}, cost ${reply.cost_usd or 0:.6f}")