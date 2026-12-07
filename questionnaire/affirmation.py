"""A Yes grounded in an exact quote from a text fact, never a No.

Many Yes/No questions have no yes/no fact, only a text fact that describes the
practice ("Incoming goods are checked against documented specifications"). The
model may then answer Yes by quoting the exact words of that fact that confirm
the whole question (``FieldInterpretation.affirming_quote``). Python only checks
what it can check mechanically:

* the quote is really in the selected fact (at least a few words),
* the sentence holding it has no limiting word ("planned", "only", "not", ...),
* the question asks for a status, and the fact is text, not a yes/no fact.

Whether the quote really answers the question is the model's reading and the
final verification's job; a missing or weak quote leaves the question blank.
A text fact never produces No: missing evidence is not No.
"""

import re

from models.knowledge import IntentSemantics
from questionnaire.semantics import normalized_words

MIN_QUOTE_WORDS = 3
# Words that limit or condition a statement: such a sentence cannot confirm a
# plain Yes ("We plan to introduce...", "only for organic lots", "if required").
LIMITING_WORDS = re.compile(
    r"\b(?:not|no|never|none|without|only|except|unless|if|when|where|whenever|"
    r"plan|plans|planned|planning|intend|intends|will|may|might|could|should|"
    r"partly|partially|some|considering|consider|future|pending|ongoing|in progress|"
    r"nicht|kein|keine|keinen|nie|ohne|nur|außer|ausser|falls|wenn|sofern|geplant|"
    r"teilweise|künftig|zukünftig|ne|pas|sauf|seulement|si)\b")
SENTENCE_END = re.compile(r"[.;!?\n]")


def _confirming_sentences(value, wanted):
    """The shortest run of whole sentences of ``value`` that holds the quote, or None."""
    sentences = [part for part in SENTENCE_END.split(value) if part.strip()]
    best = None
    for first in range(len(sentences)):
        for last in range(first, len(sentences)):
            joined = normalized_words(" ".join(sentences[first:last + 1]))
            if f" {wanted} " in f" {joined} ":
                if best is None or last - first < best[1] - best[0]:
                    best = (first, last)
                break
    return None if best is None else normalized_words(" ".join(sentences[best[0]:best[1] + 1]))


def affirmation_issue(origin, candidates):
    """Why this quote cannot confirm a Yes, or None when it can."""
    quote = origin.affirming_quote
    request = origin.request
    if request is None or request.kind != "status":
        return "affirming_quote_requires_status_question"
    if len(origin.knowledge_ids) != 1 or origin.knowledge_ids[0] not in candidates:
        return "affirming_quote_requires_one_text_fact"
    candidate = candidates[origin.knowledge_ids[0]]
    if candidate.response_type != "text":
        return "affirming_quote_requires_one_text_fact"
    wanted = normalized_words(quote)
    if len(wanted.split()) < MIN_QUOTE_WORDS:
        return "affirming_quote_too_short"
    sentence = _confirming_sentences(candidate.value, wanted)
    if sentence is None:
        return "affirming_quote_not_in_fact"
    # The whole sentence counts, not only the quoted words: "Incoming goods are
    # checked, except for samples" cannot confirm "Are incoming goods checked?".
    if LIMITING_WORDS.search(sentence):
        return "affirming_quote_limited"
    return None


def affirmed_candidate(origin, candidates):
    """The derived Yes answer for a valid quote; it keeps the text fact as its source."""
    source = candidates[origin.knowledge_ids[0]]
    semantics = (source.semantics.model_copy(update={"answer_kind": "status"}) if source.semantics
                 else IntentSemantics(topic=origin.request.topic or "general", answer_kind="status"))
    return source.model_copy(update={
        "id": f"runtime.affirmed.{origin.field_index}",
        "label": f'Confirmed by: "{origin.affirming_quote.strip()}"',
        "response_type": "boolean",
        "value": "Yes",
        "component_fact_ids": source.component_fact_ids or [source.fact_id],
        "semantics": semantics,
    })
