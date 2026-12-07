"""Decide whether a written answer matches the expected answer.

People write the same answer in different ways ("+49 40 123" vs "0049 40123",
"Ja" vs "Yes", "01.02.2026" vs "2026-02-01"). These helpers compare the
*meaning* of short answers, not their exact characters.

The result is one of three words:

- ``correct``: the expected answer is fully there (extra words are allowed);
- ``partial``: only part of the expected answer is there;
- ``wrong``: it is a different answer.
"""

from datetime import date, datetime
from difflib import SequenceMatcher
import re
import unicodedata

CORRECT, PARTIAL, WRONG = "correct", "partial", "wrong"
_RANK = {CORRECT: 2, PARTIAL: 1, WRONG: 0}

_YES = {"yes", "ja", "y", "j", "oui", "si", "tak", "x"}
_NO = {"no", "nein", "n", "non", "nie"}
_SALUTATIONS = {"mr", "mrs", "ms", "miss", "herr", "frau", "dr"}
_DATE_FORMATS = ("%d.%m.%Y", "%d.%m.%y", "%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d %B %Y", "%B %d, %Y")


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "").casefold()
    text = text.replace("’", "'").replace("“", '"').replace("”", '"')
    return " ".join(text.split()).strip(" .,:;-")


def tokens(text: str) -> set[str]:
    """Words, e-mail addresses and numbers; punctuation between them is ignored.

    Salutations such as "Ms." or "Herr" are dropped: "Erika Mustermann" and
    "Ms. Erika Mustermann" name the same person.
    """
    words = {word.strip(".-") for word in re.findall(r"[\w@.+-]+", normalize(text)) if word.strip(".-")}
    return words - _SALUTATIONS


def as_boolean(text: str) -> bool | None:
    word = normalize(text)
    if word in _YES:
        return True
    if word in _NO:
        return False
    return None


def as_date(text: str) -> date | None:
    cleaned = normalize(text).title()
    for pattern in _DATE_FORMATS:
        try:
            return datetime.strptime(cleaned, pattern).date()
        except ValueError:
            continue
    return None


def phone_digits(text: str) -> str | None:
    """The last nine digits of a phone number, so +49/0049/0 prefixes do not matter."""
    if re.search(r"[a-zA-Z@]", text or ""):
        return None
    digits = re.sub(r"\D", "", text or "")
    return digits[-9:] if len(digits) >= 7 else None


def compare(found: str, expected: str) -> str:
    """Compare one written answer with one expected answer."""
    if normalize(found) == normalize(expected):
        return CORRECT

    found_bool, expected_bool = as_boolean(found), as_boolean(expected)
    if found_bool is not None and expected_bool is not None:
        return CORRECT if found_bool == expected_bool else WRONG

    found_date, expected_date = as_date(found), as_date(expected)
    if found_date and expected_date:
        return CORRECT if found_date == expected_date else WRONG

    found_phone, expected_phone = phone_digits(found), phone_digits(expected)
    if found_phone and expected_phone:
        return CORRECT if found_phone == expected_phone else WRONG

    written, wanted = tokens(found), tokens(expected)
    if not written or not wanted:
        return WRONG
    shared = {word for word in wanted if any(_same_word(word, other) for other in written)}
    if len(shared) / len(wanted) >= 0.9:
        return CORRECT            # everything expected is there, extra words are fine
    numbers = {word for word in wanted if word.isdigit()}
    if numbers and numbers <= written and written <= wanted | numbers:
        return CORRECT            # "2009" answers "The company was founded in 2009"
    if len(shared) / len(wanted) >= 0.3:
        return PARTIAL            # for example the name without the VAT number
    if len(wanted) >= LONG_ANSWER_WORDS:
        return PARTIAL            # a free-text description in other words: a person must judge it
    return WRONG


# Descriptions this long can be right in different words or another language,
# so word overlap cannot prove them wrong. They are reported for review instead.
LONG_ANSWER_WORDS = 8


def _same_word(left: str, right: str) -> bool:
    """Equal words, or longer words that differ by a typo ("anually" / "annually").

    Only plain words get that tolerance. E-mail addresses, IDs and numbers are
    different answers when one character differs: "max.mustermann@x.example"
    is not "erika.mustermann@x.example", and "DE000000001" is not "DE000000002".
    """
    if left == right:
        return True
    if not (_plain_word(left) and _plain_word(right)):
        return False
    return min(len(left), len(right)) >= 5 and SequenceMatcher(None, left, right).ratio() >= 0.85


def _plain_word(word: str) -> bool:
    """Letters only; a hyphenated word such as "deutsch-kenianisch" counts."""
    return word.replace("-", "").isalpha()


def best_match(found: str, expected_values) -> str:
    """Compare with every acceptable answer and keep the best result."""
    results = [compare(found, value) for value in expected_values if value]
    return max(results, key=_RANK.__getitem__, default=WRONG)
