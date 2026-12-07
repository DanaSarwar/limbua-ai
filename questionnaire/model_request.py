"""One bounded structured request, shared by the three document-agent steps."""

import asyncio
from copy import deepcopy
from dataclasses import dataclass, field
import json
import re
from time import monotonic
import weakref

from models.processing import ModelRequestStatistics

from questionnaire.model_stream import (
    READING_QUIET_SECONDS, StreamedOutput, collect_model_stream, completed_response_items, final_text,
)


def response_shape(response_format, *, keyed_properties=()):
    """Readable types without repeating ID enums/per-field slots in the prompt.

    The complete schema remains the API's response_format. All actual references
    remain in the document/Knowledge/inspection as well. This is a separate,
    non-authoritative shape guide, never a truncated document or answer list.
    """
    schema = deepcopy(response_format["json_schema"]["schema"])
    for name, definition in schema.get("$defs", {}).items():
        if name.endswith("Reference"):
            definition.pop("enum", None)
    for name in keyed_properties:
        container = schema["properties"][name]
        slots = container.get("properties", {})
        if slots:
            container["additionalProperties"] = next(iter(slots.values()))
            container.pop("properties")
            container.pop("required", None)
    return json.dumps(schema, ensure_ascii=False, separators=(",", ":"))


# One waiting line per event loop and limit; see ModelSettings.max_parallel_requests.
_REQUEST_SLOTS = weakref.WeakKeyDictionary()
# How long a cancelled request may take to stop before it is abandoned.
CANCEL_GRACE_SECONDS = 2
# How often a waiting request looks again whether the server has gone quiet.
QUIET_CHECK_SECONDS = 1
# A request's longest time follows the output it may write: reading, then its whole
# token allowance at the slowest planned speed of the shared server (it wrote 60-80
# tokens per second in all, 2026-11-26), divided among the requests running with
# it. A request stops much earlier when the server goes quiet (StreamedOutput.quiet_until),
# so this generous ceiling costs nothing while the model is writing.
PLANNED_TOKENS_PER_SECOND = 40
MAX_REQUEST_SECONDS = 1800


def request_ceiling(max_tokens, sharing=1):
    """The longest one request may take while ``sharing`` requests write at the same time."""
    seconds = READING_QUIET_SECONDS + max_tokens * max(1, sharing) / PLANNED_TOKENS_PER_SECOND
    return min(MAX_REQUEST_SECONDS, seconds)


class ModelWentQuiet(TimeoutError):
    """The server sent nothing for too long: the request is stuck, not slow."""


async def within(awaitable, timeout, *, quiet_until=None):
    """Await with a time limit that cannot be blocked.

    ``asyncio.wait_for`` waits until the cancelled work has really stopped; a
    network layer that swallows the cancellation (a customer form, 2026-11-26: 1.5 hours,
    new connections the whole time) then blocks it forever. Here the caller gets
    ``TimeoutError`` at the limit (plus a short grace) and the stuck work is left
    cancelled in the background. With ``quiet_until`` (a function returning when
    the work counts as stuck, or None), it also stops early with ``ModelWentQuiet``.
    """
    task = asyncio.ensure_future(awaitable)
    end = monotonic() + max(0, timeout)
    stuck = False
    try:
        while True:
            quiet = quiet_until() if quiet_until is not None else None
            if quiet is not None and quiet <= monotonic():
                stuck = True
                break
            # Look again at least every QUIET_CHECK_SECONDS: the request may be sent meanwhile.
            wake = min(end, monotonic() + QUIET_CHECK_SECONDS, *(() if quiet is None else (quiet,)))
            done, _ = await asyncio.wait({task}, timeout=max(0, wake - monotonic()))
            if task in done or monotonic() >= end:
                break
    except asyncio.CancelledError:
        # The caller stopped (for example the user cancelled): stop the work too,
        # so its connection closes, then pass the cancellation on.
        task.cancel()
        await asyncio.wait({task}, timeout=CANCEL_GRACE_SECONDS)
        raise
    if task.done():
        return task.result()
    task.cancel()
    await asyncio.wait({task}, timeout=CANCEL_GRACE_SECONDS)
    if task.done() and not task.cancelled() and task.exception() is None:
        return task.result()      # it finished during the grace period after all
    raise ModelWentQuiet if stuck else TimeoutError


def _request_slot(configuration):
    limit = getattr(configuration, "max_parallel_requests", 4)
    slots = _REQUEST_SLOTS.setdefault(asyncio.get_running_loop(), {})
    return slots.setdefault(limit, asyncio.Semaphore(limit))


@dataclass(frozen=True)
class ModelReply:
    text: str | None = field(default=None, repr=False)
    reason: str | None = None
    partial: bool = False
    issues: tuple[str, ...] = ()
    elapsed_seconds: float = 0
    first_content_seconds: float | None = None
    response_characters: int = 0
    request_characters: int = 0
    request_tokens: int | None = None

    def statistics(self, stage, *, complete):
        return ModelRequestStatistics(stage, self.elapsed_seconds, self.first_content_seconds,
                                      self.response_characters, complete, self.request_characters,
                                      request_tokens=self.request_tokens)


def response_text(response, limit):
    try:
        choice = response.choices[0]
        content = choice.message.content
        if getattr(choice.message, "refusal", None):
            return None, "model_refused_discovery"
        if choice.finish_reason != "stop":
            return None, "incomplete_model_response"
    except (AttributeError, IndexError, TypeError):
        return None, "invalid_model_envelope"
    content = final_text(content)
    if not isinstance(content, str) or not content.strip():
        return None, "empty_model_response"
    if len(content) > limit:
        return None, "model_response_exceeds_limit"
    return content, None


async def request_model(*, client, configuration, messages, response_format,
                        timeout, max_tokens=24000, max_response_chars=100000,
                        allow_partial=True, has_images=False, on_first_content=None):
    """Never retry, switch providers, log provider bodies or accept a refusal.

    ``on_first_content`` is called once when the first answer text arrives, so a
    caller can start requests that share this one's beginning only after the
    server has read it.
    """
    output = StreamedOutput(max_response_chars, on_first_content=on_first_content)
    request_characters = 0
    for message in messages:
        content = message["content"]
        if isinstance(content, str):
            request_characters += len(content)
        else:
            request_characters += sum(len(part["text"]) for part in content
                                      if isinstance(part.get("text"), str))

    # Every request is measured before it is sent; one that does not fit the
    # model's window is refused here and never truncated (request_budget.py).
    size = None
    if getattr(configuration, "context_tokens", None):
        from questionnaire.request_budget import measure_request
        try:
            # The exact count is optional: without an answer the estimate decides.
            size = await within(measure_request(configuration, messages, reply_tokens=max_tokens),
                                min(timeout, 45))
        except TimeoutError:
            from questionnaire.request_budget import RequestSize, estimate_tokens, input_budget
            size = RequestSize(estimate_tokens(messages), input_budget(configuration, max_tokens))
        if not size.fits:
            return ModelReply(None, "request_exceeds_budget",
                              issues=(f"request_tokens.{size.tokens}", f"request_budget.{size.budget_tokens}"),
                              request_characters=request_characters, request_tokens=size.tokens)

    async def generate():
        # Waiting for a free slot counts against this request's deadline.
        async with _request_slot(configuration):
            output.sent_at = monotonic()    # the quiet limit starts now, not while waiting for a slot
            response = await client.with_options(timeout=timeout, max_retries=0).chat.completions.create(
                **configuration.request_options(), temperature=0, stream=True,
                response_format=response_format, max_tokens=max_tokens, messages=messages)
            return await collect_model_stream(response, output) if hasattr(response, "__aiter__") else response

    text, reason, partial, issues = None, None, False, []
    try:
        response = await within(generate(), timeout, quiet_until=output.quiet_until)
        text, reason = response_text(response, max_response_chars)
        if output.issue:
            reason = output.issue
        recover = allow_partial and reason in {"incomplete_model_response", "model_response_exceeds_limit"}
        if recover and getattr(response.choices[0], "finish_reason", None) not in {None, "length"}:
            recover = False
        if recover:
            content = output.text or final_text(response.choices[0].message.content) or ""
            text = completed_response_items(content[:max_response_chars])
            partial = bool(text)
    except asyncio.CancelledError:
        raise
    except TimeoutError as error:
        reason = "model_went_quiet" if isinstance(error, ModelWentQuiet) else "discovery_deadline_exhausted"
        text = completed_response_items(output.text) if allow_partial and not output.refusal else None
        partial = bool(text)
    except Exception as error:
        status = getattr(error, "status_code", None)
        reason = f"model_http_{status}" if type(status) is int and 100 <= status <= 599 else "discovery_request_failed"
        if reason == "discovery_request_failed":
            kind = type(error).__name__
            module = type(error).__module__
            trusted = module.startswith(('openai', 'httpx', 'httpcore', 'json', 'pydantic')) or module == 'builtins'
            safe_kind = kind if trusted and re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,63}', kind) else "unclassified"
            issues.append("model_error_type." + safe_kind)
            if allow_partial and not output.refusal:
                text = completed_response_items(output.text)
                partial = bool(text)
        body = getattr(error, "body", None)
        detail = str(body if body is not None else getattr(error, "message", ""))[:10000].casefold()
        for keyword in ('uniqueItems', 'grammar', 'response_format', 'max_tokens'):
            if keyword.casefold() in detail:
                issues.append('model_error_hint.' + keyword)
        if (status in {None, 400, 413, 422} and 'context' in detail
                and ('token' in detail or 'input length' in detail)
                and any(term in detail for term in ('maximum', 'exceed', 'too long', 'limit'))):
            reason = 'single_request_context_exceeds_limit'
            limit = re.search(r'maximum context (?:length|window)\D{0,30}([\d,]+)', detail)
            if limit and 1000 <= (tokens := int(limit[1].replace(',', ''))) <= 10_000_000:
                issues.append(f"model_context_limit.{tokens}")
        if (has_images and status in {400, 415, 422} and "image" in detail
                and any(term in detail for term in ("not supported", "unsupported", "does not support", "text-only"))):
            issues.append("document_images_not_supported")
    if output.refusal:
        text, reason, partial = None, "model_refused_discovery", False
    elapsed = monotonic() - output.started_at
    characters = output.characters or len(text or "")
    first_content = output.first_content_seconds
    if first_content is None and text:
        first_content = elapsed  # Non-streaming injected clients return once.
    return ModelReply(text, reason, partial, tuple(issues), elapsed, first_content, characters, request_characters,
                      size.tokens if size is not None else None)
