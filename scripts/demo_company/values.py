"""Small helpers to write fact values readably: plain Python values plus two special forms."""

from typing import NamedTuple


class Text(NamedTuple):
    """The same approved answer in English and German."""
    en: str
    de: str


class Amount(NamedTuple):
    """A number with its unit, for example ``Amount(24, "months", "24 months", "24 Monate")``."""
    number: int | float
    unit: str
    en: str
    de: str


def fact_value(value) -> dict:
    """The contract's typed value for one Python value (a boolean is checked before a number)."""
    if isinstance(value, Text):
        return {"type": "text", "data": value.en, "display": {"en": value.en, "de": value.de}}
    if isinstance(value, Amount):
        return {"type": "quantity", "data": value.number, "unit": value.unit, "display": {"en": value.en, "de": value.de}}
    for python_type, name in ((bool, "boolean"), (int, "number"), (list, "list"), (str, "text")):
        if isinstance(value, python_type):
            return {"type": name, "data": value}
    raise TypeError(f"Unsupported demo value: {value!r}")


def shown(value) -> str:
    """The value as a source document prints it (English, with German where both exist)."""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (Text, Amount)):
        return value.en if value.en == value.de else f"{value.en} / {value.de}"
    return ", ".join(value) if isinstance(value, list) else str(value)
