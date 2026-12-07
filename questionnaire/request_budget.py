"""Measure every model request against the model's context window before sending it.

AGENTS rule: every request must fit. A request that would not fit is never sent
and never truncated; the caller splits the work (see ``sections``) or reports
the part as unprocessed.

Two measurements are used:

- an **estimate** from the characters of the messages and the number of page
  pictures. It is deliberately on the high side, so planning never assumes that
  something fits when it does not. Measured on a Qwen model (2026-11-21): 3.4-3.8
  characters per token for these JSON-heavy requests and about 1,750-1,950
  tokens per page picture;
- an **exact count** from the server's tokenizer, when the server offers one
  (vLLM's ``/tokenize``). It is asked only when the estimate is close to the
  limit, because each count is one extra small request.
"""

from dataclasses import dataclass
import json
import math

# Planning uses fewer characters per token than measured, so estimates run high.
CHARS_PER_TOKEN = 3.2
IMAGE_TOKENS = 2500
# Room for chat-template tokens and estimation error, as a share of the window.
SAFETY_SHARE = 0.03
# Below this share of the budget the estimate is trusted without an exact count.
EXACT_COUNT_FROM = 0.85


@dataclass(frozen=True)
class RequestSize:
    estimated_tokens: int
    budget_tokens: int
    exact_tokens: int | None = None

    @property
    def tokens(self) -> int:
        return self.exact_tokens if self.exact_tokens is not None else self.estimated_tokens

    @property
    def fits(self) -> bool:
        return self.tokens <= self.budget_tokens


def input_budget(configuration, reply_tokens: int) -> int:
    """Prompt tokens a request may use: the window minus the reply and a margin."""
    window = configuration.context_tokens
    return max(0, window - reply_tokens - math.ceil(window * SAFETY_SHARE))


def text_characters(messages) -> int:
    total = 0
    for message in messages:
        content = message["content"]
        if isinstance(content, str):
            total += len(content)
        else:
            total += sum(len(part["text"]) for part in content if isinstance(part.get("text"), str))
    return total


def image_count(messages) -> int:
    return sum(1 for message in messages if not isinstance(message["content"], str)
               for part in message["content"] if part.get("type") == "image_url")


def estimate_tokens(messages) -> int:
    return math.ceil(text_characters(messages) / CHARS_PER_TOKEN) + image_count(messages) * IMAGE_TOKENS


def estimate_payload_tokens(payload) -> int:
    """Estimate a JSON payload as it is sent (compact encoding)."""
    return math.ceil(len(json.dumps(payload, ensure_ascii=False, separators=(",", ":"))) / CHARS_PER_TOKEN)


async def exact_tokens(configuration, messages, *, timeout=30) -> int | None:
    """Ask the server's tokenizer; None when the server has none or does not answer."""
    if configuration.request_style != "qwen-vllm":
        return None
    import httpx
    base = configuration.base_url.removesuffix("/v1")
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(f"{base}/tokenize",
                                         json={"model": configuration.model, "messages": messages})
        if response.status_code != 200:
            return None
        count = response.json().get("count")
        return count if isinstance(count, int) and count >= 0 else None
    except (httpx.HTTPError, ValueError):
        return None


async def measure_request(configuration, messages, *, reply_tokens: int) -> RequestSize:
    """Estimate first; count exactly only near or above the limit."""
    budget = input_budget(configuration, reply_tokens)
    estimated = estimate_tokens(messages)
    if estimated <= budget * EXACT_COUNT_FROM:
        return RequestSize(estimated, budget)
    return RequestSize(estimated, budget, await exact_tokens(configuration, messages))
