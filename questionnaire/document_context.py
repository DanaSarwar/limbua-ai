"""Resolve a named customer from native text, without selecting any answers."""

from dataclasses import dataclass

from questionnaire.semantics import normalized_words


@dataclass(frozen=True)
class DocumentCustomer:
    identifier: str
    source_ids: tuple[str, ...]


def document_customer(inventory, customers):
    """Require one catalog identity and strong, visible naming evidence.

    A full multiword name, a standalone customer caption, or a short brand in
    two different containers establishes naming. Duplicate cell/paragraph/segment
    views do not count as independent occurrences. Multiple named customers stay
    unresolved. Filenames, hidden text and formulas supply no evidence.
    """
    matches = {}
    for identifier, customer in customers.items():
        names = {normalized_words(name) for name in
                 (customer.name, customer.legal_name, *customer.aliases) if name}
        names.discard("")
        found, containers, strong = [], set(), False
        for source in inventory.sources:
            if source.hidden or source.has_formula or source.text_span is not None:
                continue
            text = normalized_words(source.text)
            observed = [name for name in names if f" {name} " in f" {text} "]
            if not observed:
                continue
            position = dict(source.coordinates)
            position.pop("cell_paragraph_index", None)
            containers.add(tuple(position.items()))
            found.append(source.source_id)
            strong |= any(" " in name or text == name for name in observed)
        if found:
            matches[identifier] = (tuple(found), strong or len(containers) >= 2)
    if len(matches) != 1:
        return None
    identifier, (sources, strong) = next(iter(matches.items()))
    return DocumentCustomer(identifier, sources) if strong else None
