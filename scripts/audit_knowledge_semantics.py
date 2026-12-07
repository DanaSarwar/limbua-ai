"""Read-only, answer-free context audit for CLI development and a future UI."""

import argparse
from collections import defaultdict
from datetime import date
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from knowledge.base import load_knowledge_base, resolve_context
from knowledge.audit import audit_knowledge_health
from knowledge.semantic_audit import normalized_words, semantic_mismatch
from models.knowledge import KnowledgeBase, KnowledgeCandidate
from models.questionnaire import DocumentField
from questionnaire.service import current_questionnaire_request


def audit_knowledge(knowledge: KnowledgeBase, *, root: Path | None = None, as_of: date | None = None) -> dict:
    """Link facts by their existing predicate and flag wording requiring review.

    This checks metadata, not whether a source proves a business assertion.
    Neither fact values nor evidence contents appear in the report.
    """
    issues = []
    guarded_aliases = []
    aliases = defaultdict(set)
    predicate_topics = defaultdict(set)
    for identifier, intent in knowledge.intents.items():
        if intent.semantics is None:
            issues.append({"intent_id": identifier, "reason": "missing_semantics"})
            continue
        topic = knowledge.catalog.topics[intent.semantics.topic]
        predicate_topics[intent.selector.predicate].add(intent.semantics.topic)
        candidate = KnowledgeCandidate(
            id=identifier, intent_id=identifier, label=intent.label,
            category=intent.category, questions=intent.questions,
            response_type=intent.response_type, fact_id="audit", value="",
            semantics=intent.semantics, topic_aliases=topic.aliases,
            conflicting_topic_aliases=[
                alias for other in topic.conflicts_with
                for alias in knowledge.catalog.topics[other].aliases
            ],
        )
        for questions in intent.questions.values():
            for question in questions:
                normalized = normalized_words(question)
                aliases[normalized].add(identifier)
                field = DocumentField(field_index=0, label=question)
                reason = semantic_mismatch(field, candidate)
                if reason == "missing_required_topic_context":
                    # Expected: this alias may be used only with a topic cue.
                    guarded_aliases.append({"intent_id": identifier, "question": question,
                                           "required_topic": intent.semantics.topic})
                    continue
                if reason:
                    issues.append({"intent_id": identifier, "question": question, "reason": reason})
                elif (
                    re.search(r"\b(?:if yes|if so|they|these|those|the specifications)\b", normalized)
                    and not intent.semantics.requires_topic_context
                ):
                    issues.append({"intent_id": identifier, "question": question,
                                   "reason": "context_dependent_wording_to_review"})
    collisions = [
        {"question": question, "intent_ids": sorted(identifiers)}
        for question, identifiers in sorted(aliases.items()) if len(identifiers) > 1
    ]
    fact_topics = {
        identifier: sorted(predicate_topics[fact.predicate])
        for identifier, fact in knowledge.facts.items()
    }
    report = {
        "summary": {
            "facts": len(knowledge.facts), "intents": len(knowledge.intents),
            "topics": len(knowledge.catalog.topics),
            "context_required_intents": sum(
                bool(intent.semantics and intent.semantics.requires_topic_context)
                for intent in knowledge.intents.values()
            ),
            "wording_review_items": len(issues), "alias_collisions": len(collisions),
            "aliases_requiring_surrounding_context": len(guarded_aliases),
            "facts_without_topic_link": sum(not topics for topics in fact_topics.values()),
        },
        "wording_review": issues, "alias_collisions": collisions,
        "guarded_aliases": guarded_aliases,
        "fact_topics": fact_topics,
    }
    if root is not None:
        today = as_of or date.today()
        contexts = {}
        # The ordinary setup needs Knowledge's default profile (contract 2.2). Standalone fixtures
        # and older/custom knowledge still receive all their saved-profile checks.
        for product in [None, *knowledge.catalog.products] if knowledge.metadata.default_profile else []:
            for respondent in knowledge.catalog.entities:
                request = current_questionnaire_request(Path("audit.docx"), Path("unused.docx"),
                    product_id=product, respondent_id=respondent, signer_id=None)
                key = f"ordinary:{product or 'general'}:{respondent}"
                try:
                    contexts[key] = resolve_context(knowledge, request.profile_id, role_overrides=request.role_overrides,
                        as_of=today, completion_date=today)
                except ValueError:
                    contexts[key] = None
        report["health"] = audit_knowledge_health(knowledge, root=root, as_of=today, contexts=contexts)
        report["summary"].update(report["health"]["summary"])
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--knowledge", type=Path)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1],
                        help="Project root containing examples/ and data/evidence/.")
    parser.add_argument("--as-of", type=date.fromisoformat, default=date.today(), help="Reference date (YYYY-MM-DD).")
    parser.add_argument("--json", action="store_true", help="Include answer-free review items and fact/topic links.")
    args = parser.parse_args()
    knowledge = load_knowledge_base(args.knowledge) if args.knowledge else load_knowledge_base()
    report = audit_knowledge(knowledge, root=args.root, as_of=args.as_of)
    print(json.dumps(report if args.json else report["summary"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
