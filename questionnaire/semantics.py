"""Explicit requested-answer kinds and text normalization; no fact selection.

Unknown wording remains the model's interpretation task. A native text target
alone does not establish the kind of answer it requests.
"""

import re
import unicodedata

from models.questionnaire import DocumentField


# A courtesy title before a name ("Ms.", "Herr"); it is not part of the name itself.
SALUTATION = re.compile(r"^(?:mr|mrs|ms|miss|dr|herr|frau|hr|fr)\.?$", re.IGNORECASE)


def normalized_words(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(re.sub(r"[^\w]+", " ", text).split())


# An option that states absence: "No", "Not contained", "None", "Free from".
# Only a fact whose value is No may tick it, and a Yes fact never may.
_NEGATIVE_OPTION = re.compile(
    r"(?:no|nein|non|none|kein[e]?|not (?:contained|present|used|applicable to (?:us|the product))|absent|"
    r"free(?: from)?|does not contain|contains no|nicht (?:enthalten|vorhanden|verwendet)|frei(?: von)?)")


# A caption that begins by stating absence: "Not Added and Not Expected to be Present".
# Kept narrow: "No added sugar" or "Non-GMO" are positive claims, not absence boxes.
_NEGATIVE_STATEMENT = re.compile(r"not (?:added|present|contained|used|expected|detected)\b")


# One word that turns a statement into its negation ("is implemented" / "is not implemented").
_NEGATION_WORDS = {"not", "nicht", "no", "kein", "keine", "non", "pas", "ne"}


def negated_pair(labels) -> dict[str, str]:
    """{"Yes": label, "No": label} for two captions that differ only by one negation word.

    "wird umgesetzt" / "wird nicht umgesetzt" or "is implemented" / "is not
    implemented" are a Yes/No pair; any other pair or a larger group is not.
    """
    if len(labels) != 2:
        return {}
    first, second = labels
    for positive, negative in ((first, second), (second, first)):
        kept, removed = normalized_words(positive).split(), normalized_words(negative).split()
        negations = [index for index, word in enumerate(removed) if word in _NEGATION_WORDS]
        if len(negations) == 1 and removed[:negations[0]] + removed[negations[0] + 1:] == kept:
            return {"Yes": positive, "No": negative}
    return {}


def is_negative_option(label: str) -> bool:
    words = normalized_words(label)
    return bool(_NEGATIVE_OPTION.fullmatch(words) or _NEGATIVE_STATEMENT.match(words))


def is_absence_answer(label: str) -> bool:
    """A bare "None" / "No" / "Not contained": the answer to the whole list, never one column of several."""
    return bool(_NEGATIVE_OPTION.fullmatch(normalized_words(label)))


def is_generic_detail(label: str) -> bool:
    generic_labels = {
        "please specify", "specify", "which ones", "which one",
        "please explain", "please describe", "please provide details",
        "please describe the measures taken",
        "bitte beschreiben sie die getroffenen massnahmen",
    }
    # Numbered bilingual rows still request generic detail. Each translation
    # must be generic; a specific subject in either half keeps its own meaning.
    labels = [re.sub(r"^(?:\d+\s+)*", "", normalized_words(part))
              for part in label.split("/") if part.strip()]
    return bool(labels) and all(part in generic_labels for part in labels)


def requested_answer_kind(field: DocumentField) -> str | None:
    """Identify explicit requests; a generic 'specify' requests detail, not a list."""
    text = normalized_words(field.label)
    if is_generic_detail(field.label):
        # Only explicitly generic follow-ups inherit the requested object.
        # A complete question keeps its own meaning even under another heading.
        if re.search(r"\b(?:describe|explain|beschreiben|erläutern)\b", text):
            return "description"
        context = normalized_words(" ".join(field.context_labels))
        if re.search(r"\b(?:certificates?|certifications?|gfsi|standards?)\b", context):
            return "list"
        if re.search(r"\blaborator(?:y|ies)\b", context):
            return "name"
        return "detail"
    if re.search(r"\b(?:how often|at what (?:intervals?|frequency)|wie oft|wie häufig|in welchen abständen)\b", text):
        return "frequency"
    if re.search(r"\b(?:describe|explain|beschreiben|erläutern)\b", text):
        return "description"
    if re.search(r"\b(?:which|what|specify|list|name|welche|nennen)\b.*\b(?:certifications?|certificates?|standards?)\b", text):
        return "list"
    if re.search(r"\b(?:which|what|specify|name)\b.*\blaborator(?:y|ies)\b|\blaboratory name\b", text):
        return "name"
    if re.search(r"\b(?:specify|please list|please enter|please state|please indicate|please provide details|angeben|bitte nennen)\b", text):
        return "detail"
    # A writable text cell can still ask a closed Yes/No question. Check detail
    # requests first so a separate "describe" target keeps its own meaning.
    if re.search(
            r"^(?:\d+\s+)*(?:is|are|do|does|did|has|have|was|were|"
            r"ist|sind|wird|werden|hat|haben|gibt es|czy)\b", text,
    ):
        return "status"
    return None
