"""Rank saved supporting files for manual selection, never approve answers."""

import re

from knowledge.certificates import certificate_documents, certificate_names
from models.knowledge import KnowledgeBase, certificate_alias_key

FLOWCHART_WORDING = re.compile(
    r"\b(?:flow[\s-]*chart\w*|process(?:ing)?[\s-]+(?:flow|diagram)\w*|"
    r"flussdiagramm\w*|prozess(?:ablauf|fluss|diagramm)\w*|ablaufdiagramm\w*)\b",
    re.IGNORECASE,
)


def _product_names(knowledge: KnowledgeBase, product_id: str) -> set[str]:
    product = knowledge.catalog.products[product_id]
    names = {certificate_alias_key(name) for name in [product.name, *product.aliases]}
    return names | {name.removeprefix("organic ") for name in names}


def _mentions(text: str, names: set[str]) -> bool:
    normalized = certificate_alias_key(text)
    return any(re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", normalized) for name in names)


def existing_file_matches(knowledge: KnowledgeBase, text: str, product_id: str | None = None) -> dict[str, bool]:
    """Mentioned standards/flow charts go first; every attachment needs a click.

    Product labels only rank the flow-chart list. They do not establish evidence
    coverage, change facts, hide other files or select a document automatically.
    """
    requested = certificate_names(knowledge, text)
    if "gfsi" in requested:
        requested |= {"ifs", "brc"}
    matches = {identifier: bool(names & requested)
               for identifier, names in certificate_documents(knowledge).items()}
    names_by_product = {identifier: _product_names(knowledge, identifier)
                        for identifier in knowledge.catalog.products}
    wanted = {identifier for identifier, names in names_by_product.items() if _mentions(text, names)}
    if not wanted and product_id in knowledge.catalog.products:
        wanted.add(product_id)
    for identifier in list(wanted):
        parent_id = knowledge.catalog.products[identifier].parent_id
        while parent_id is not None:
            wanted.add(parent_id)
            parent_id = knowledge.catalog.products[parent_id].parent_id
    for identifier, source in knowledge.sources.items():
        if (source.kind == "process_document" and source.confidentiality != "restricted"
                and FLOWCHART_WORDING.search(source.title)):
            matches[identifier] = bool(FLOWCHART_WORDING.search(text)) and (
                not wanted or any(_mentions(source.title, names_by_product[product]) for product in wanted)
            )
    return matches
