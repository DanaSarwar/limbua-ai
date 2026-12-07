"""Certificate document navigation, deliberately separate from answer evidence.

Names group files for a human to inspect. They never establish a certificate's
holder, product/site coverage, approval or applicability to a questionnaire.
"""

import re

from models.knowledge import KnowledgeBase, certificate_alias_key


def certificate_names(knowledge: KnowledgeBase, text: str) -> set[str]:
    """Recognize the existing vocabulary and explicit certification predicates."""
    names = {identifier: {identifier, item.display_name, *item.aliases}
             for identifier, item in knowledge.catalog.certificates.items()}
    for fact in knowledge.facts.values():
        parts = fact.predicate.split(".")
        if len(parts) >= 3 and parts[0] == "certification":
            names.setdefault(parts[1], {parts[1]})
    normalized = certificate_alias_key(text)
    return {identifier for identifier, aliases in names.items()
            if any(re.search(r"(?<!\w)" + re.escape(certificate_alias_key(alias)) + r"(?!\w)", normalized)
                   for alias in aliases)}


def certificate_documents(knowledge: KnowledgeBase) -> dict[str, set[str]]:
    """Associate registered, non-restricted certificate files by standard name."""
    return {identifier: certificate_names(knowledge, source.title)
            for identifier, source in knowledge.sources.items()
            if source.kind == "certificate" and source.confidentiality != "restricted"}
