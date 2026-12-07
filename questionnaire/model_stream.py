"""Bounded model text and recovery of complete items from an interrupted reply.

No missing bracket, value or item is invented. Recovered objects still pass the
normal item, native-reference, confidence and factual checks. Refusals and user
cancellation never produce a recovered result.
"""

from dataclasses import dataclass, field
import asyncio
import inspect
import json
from types import SimpleNamespace
from typing import Callable
from time import monotonic

# A request runs as long as the server keeps working on it (see quiet_until).
# Reading a long request took up to 60 s on the shared server (2026-11-26), and
# writing comes in steady small pieces, so a longer silence means it is stuck.
READING_QUIET_SECONDS = 180
WRITING_QUIET_SECONDS = 90


def final_text(content):
    """Separate final text from Mistral's optional private thinking chunks."""
    if isinstance(content, str):
        return content
    if isinstance(content, list) and all(isinstance(part, dict)
            and (part.get("type") == "thinking" or
                 part.get("type") == "text" and isinstance(part.get("text"), str)) for part in content):
        return "".join(part["text"] for part in content if part["type"] == "text")
    return None


def json_content(text, *, partial=False):
    """Unwrap one JSON code fence; never search prose for a JSON fragment."""
    stripped = text.strip()
    first, separator, rest = stripped.partition("\n")
    if separator and first.casefold() in {"```json", "```"}:
        if rest.endswith("\n```"):
            return rest[:-4].strip()
        if partial:
            return rest
    return stripped


@dataclass
class StreamedOutput:
    limit: int
    parts: list[str] = field(default_factory=list, repr=False)
    characters: int = 0
    finish_reason: str | None = None
    refusal: bool = False
    issue: str | None = None
    started_at: float = field(default_factory=monotonic, repr=False)
    first_content_seconds: float | None = None
    # Called once when the first answer text arrives: the server has read the request.
    on_first_content: Callable[[], None] | None = field(default=None, repr=False)
    sent_at: float | None = field(default=None, repr=False)        # set when the request leaves
    last_text_at: float | None = field(default=None, repr=False)

    def quiet_until(self):
        """When the server counts as stuck if no new text arrives; None while not yet sent."""
        if self.sent_at is None:
            return None                     # still waiting for a free request slot
        if self.last_text_at is None:
            return self.sent_at + READING_QUIET_SECONDS
        return self.last_text_at + WRITING_QUIET_SECONDS

    @property
    def text(self):
        return "".join(self.parts)

    def envelope(self):
        message = SimpleNamespace(content=self.text, refusal=self.refusal)
        return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason=self.finish_reason)])


async def collect_model_stream(stream, output):
    """Consume one request, closing its socket on completion or cancellation."""
    try:
        async for chunk in stream:
            choices = getattr(chunk, "choices", ())
            if not choices:
                continue  # Usage/keep-alive chunks contain no answer text.
            choice = choices[0]
            delta = choice.delta
            output.refusal |= bool(getattr(delta, "refusal", None))
            if output.refusal:
                break
            if getattr(delta, "reasoning_content", None) or getattr(delta, "reasoning", None):
                output.last_text_at = monotonic()   # private thinking also shows the server is working
            content = getattr(delta, "content", None)
            if content is not None:
                text = final_text(content)
                if text is None:
                    output.issue = "invalid_model_envelope"
                    break
                if text:
                    output.last_text_at = monotonic()
                if text and output.first_content_seconds is None:
                    output.first_content_seconds = monotonic() - output.started_at
                    if output.on_first_content is not None:
                        output.on_first_content()
                remaining = output.limit - output.characters
                output.parts.append(text[:remaining])
                output.characters += min(len(text), remaining)
                if len(text) > remaining:
                    output.issue = "model_response_exceeds_limit"
                    break
            if getattr(choice, "finish_reason", None):
                output.finish_reason = choice.finish_reason
                break  # Compatible endpoints may keep the SSE connection open.
    finally:
        close = getattr(stream, "close", None) or getattr(stream, "aclose", None)
        if close is not None:
            result = close()
            if inspect.isawaitable(result):
                try:
                    await asyncio.wait_for(result, timeout=1)
                except (TimeoutError, OSError):
                    pass  # A failed socket close cannot erase received text.
    return output.envelope()


def completed_response_items(text):
    """Read complete response entries only, stopping at an unfinished item.

    JSONDecoder handles quotes, escapes and nested arrays. Searching for braces
    or adding closing punctuation could mistake a partial string for a value.
    This helper is used only for interrupted/length-limited responses, never to
    accept malformed JSON reported as a successfully completed reply.
    """
    text = json_content(text, partial=True)
    def unique_object(pairs):
        values = {}
        for key, value in pairs:
            if key in values:
                raise ValueError("Duplicate response key.")
            values[key] = value
        return values

    decoder = json.JSONDecoder(object_pairs_hook=unique_object)
    allowed = {"fields", "target_decisions", "field_edits", "remove_question_ids"}
    recovered = {}
    position = 0

    def whitespace(index):
        while index < len(text) and text[index].isspace():
            index += 1
        return index

    position = whitespace(position)
    if position >= len(text) or text[position] != "{":
        return None
    position += 1
    try:
        while position < len(text):
            position = whitespace(position)
            key, position = decoder.raw_decode(text, position)
            if not isinstance(key, str) or key in recovered:
                break
            position = whitespace(position)
            if text[position] != ":":
                break
            position = whitespace(position + 1)
            if key == "field_edits" and text[position] == "{":
                items = recovered[key] = {}
                position = whitespace(position + 1)
                while position < len(text) and text[position] != "}":
                    identifier, position = decoder.raw_decode(text, position)
                    if not isinstance(identifier, str):
                        raise ValueError()
                    if identifier in items:
                        items.pop(identifier)
                        raise ValueError("Duplicate question edit.")
                    position = whitespace(position)
                    if text[position] != ":":
                        break
                    value, position = decoder.raw_decode(text, whitespace(position + 1))
                    items[identifier] = value
                    position = whitespace(position)
                    if text[position] != ",":
                        break
                    position = whitespace(position + 1)
                if text[position] != "}":
                    break
                position += 1
            elif key in allowed - {"field_edits"} and text[position] == "[":
                items = recovered[key] = []
                position = whitespace(position + 1)
                while position < len(text) and text[position] != "]":
                    value, position = decoder.raw_decode(text, position)
                    items.append(value)
                    position = whitespace(position)
                    if text[position] != ",":
                        break
                    position = whitespace(position + 1)
                if text[position] != "]":
                    break
                position += 1
            else:
                _, position = decoder.raw_decode(text, position)
            position = whitespace(position)
            if text[position] != ",":
                break
            position += 1
    except (ValueError, IndexError):
        pass  # Only objects decoded in full have entered recovered arrays.
    return json.dumps(recovered, ensure_ascii=False) if any(recovered.values()) else None
