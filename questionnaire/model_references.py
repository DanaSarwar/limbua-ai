"""Readable model references, resolved exactly to observed document locations.

These are temporary labels, not new knowledge IDs. No text/value is rewritten,
and unknown references remain invalid. Exact original text citations can bind
only within the observed native location described below.
"""

from dataclasses import dataclass
from copy import deepcopy
import json
import re

from openpyxl.utils.cell import get_column_letter

from models.interpretation import AnswerSelection, DocumentInterpretation, FieldInterpretation, QuestionMapping
from models.questionnaire import AnswerType


def company_request_content(payload):
    """Encode one request as compact JSON text.

    v0.9.9: the request carries the eligible answers and their fact details
    (``fact_context``), not the full Knowledge handbook. Only eligible answers
    can be used for filling, and the handbook alone was about 83k tokens, so
    sending it with every request made larger forms overflow the model.
    """
    return [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, separators=(",", ":"))}]


def resolve_exact_source_text(proposal, inventory, offered_source_ids, aliases):
    """Bind literal citations to observed text at the model's native target.

    Some compatible providers ignore source-ID enums and return original labels.
    Question text must match its own row/cell, or the immediately preceding body
    paragraph for a paragraph blank. Context must match the nearest preceding
    occurrence. Only whitespace may differ. Unknown IDs, ambiguous duplicates,
    hidden/formula sources and unrelated rows are never guessed or substituted.
    """
    offered = set(offered_source_ids)
    sources = {source.source_id: source for source in inventory.sources}
    indexes = [index for index, region in enumerate(inventory.regions)
               if set(proposal.target_ids).intersection(region.target_ids)]
    if not indexes:
        return proposal
    question_indexes = set(indexes)
    first = min(indexes)
    own_sources = [sources[identifier] for index in indexes
                   for identifier in inventory.regions[index].source_ids]
    if first > 0 and all("table_index" not in dict(source.coordinates)
                         and "sheet_index" not in dict(source.coordinates) for source in own_sources):
        question_indexes.add(first - 1)

    def normalized(value):
        return " ".join(value.split())

    def matches(value, index):
        return {aliases.get(identifier, identifier) for identifier in inventory.regions[index].source_ids
                if identifier in offered and not sources[identifier].hidden and not sources[identifier].has_formula
                and sources[identifier].text.strip() and normalized(sources[identifier].text) == normalized(value)}

    def resolved(value, *, context):
        if value in sources or re.fullmatch(r"(?:[STRG]\d+[.\w]*|[pst]\d+(?:\.[\w]+)*)", value):
            return value  # A mistyped/unoffered ID must stay rejected as an ID.
        if context:
            for index in range(first, -1, -1):
                found = matches(value, index)
                if found:
                    return next(iter(found)) if len(found) == 1 else value
            return value
        found = set().union(*(matches(value, index) for index in question_indexes))
        return next(iter(found)) if len(found) == 1 else value

    return proposal.model_copy(update={
        "question_source_ids": tuple(resolved(value, context=False) for value in proposal.question_source_ids),
        "context_source_ids": tuple(resolved(value, context=True) for value in proposal.context_source_ids),
    })


def _labels(identifiers, prefix):
    return {identifier: f"{prefix}{number}" for number, identifier in enumerate(identifiers, 1)}


def _cell_reference(coordinates):
    position = dict(coordinates)
    return f"{position['sheet_index'] + 1}.{get_column_letter(position['column_index'] + 1)}{position['row_index'] + 1}"


@dataclass(frozen=True)
class ModelReferences:
    sources: dict[str, str]
    targets: dict[str, str]
    answers: dict[str, str]
    regions: dict[str, str]

    @classmethod
    def for_document(cls, inventory, knowledge):
        sources = _labels((source.source_id for source in inventory.sources), "S")
        targets = _labels((target.target_id for target in inventory.targets), "T")
        regions = _labels((region.region_id for region in inventory.regions), "R")
        if inventory.format_name == "XLSX":
            # Readable observed addresses avoid confusing source ordinals with
            # row numbers. These labels still resolve only to inventoried cells.
            sources = {source.source_id: "S" + _cell_reference(source.coordinates) for source in inventory.sources}
            targets = {target.target_id: "T" + _cell_reference(target.coordinates) for target in inventory.targets}
            by_source = {source.source_id: source for source in inventory.sources}
            regions = {}
            for region in inventory.regions:
                position = dict(by_source[region.source_ids[0]].coordinates)
                regions[region.region_id] = f"R{position['sheet_index'] + 1}.row{position['row_index'] + 1}"
        # Short answer references save repeated descriptive IDs in every reply.
        # Avoid collisions with real eligible IDs so readable older replies
        # cannot be mistaken for another record's temporary reference.
        prefix = "K"
        answers = _labels(sorted(knowledge.candidate_ids), prefix)
        while set(answers.values()).intersection(knowledge.candidate_ids):
            prefix += "_"
            answers = _labels(sorted(knowledge.candidate_ids), prefix)
        return cls(
            sources=sources, targets=targets,
            answers=answers,
            regions=regions,
        )

    def company_context(self, knowledge):
        """Every eligible answer value, its meaning and its facts' details.

        Canonical facts, source qualifications and local eligibility are
        unchanged; Python still checks every selected answer.
        """
        context = deepcopy(knowledge.context)
        for answer in context["eligible_answers"]:
            native = answer["id"]
            answer.update(id=self.answers[native], knowledge_id=native)
        for contact in context.get("current_contacts", {}).values():
            contact["answer_ids"] = [self.answers[identifier] for identifier in contact["answer_ids"]]
        context["answer_reference_contract"] = (
            "Return eligible_answers.id (temporary K references). knowledge_id names its original "
            "eligible record. fact_context gives each fact's subject, predicate, scope, notes and "
            "dates. Only eligible_answers can fill a field; every eligible value is present.")
        return context

    def document(self, payload):
        """Encode observed references only; preserve original text/coordinates."""
        for region in payload["regions"] + payload.get("context_regions", []):
            region["region_id"] = self.regions[region["region_id"]]
            for source in region["sources"]:
                source["source_id"] = self.sources[source["source_id"]]
                source["source_aliases"] = [self.sources[identifier] for identifier in source.get("source_aliases", [])]
                if "parent_id" in source:
                    source["parent_id"] = self.regions.get(source["parent_id"], source["parent_id"])
            for target in region.get("targets", []):
                target["target_id"] = self.targets[target["target_id"]]
                if "source_id" in target:
                    target["source_id"] = self.sources[target["source_id"]]
                if target.get("label_source_id"):
                    target["label_source_id"] = self.sources[target["label_source_id"]]
                target["nearby_text_ids"] = [self.sources[identifier] for identifier in target.get("nearby_text_ids", [])]
        return payload

    def interpretation(self, interpretation, *, decode):
        """Translate typed reference positions, never arbitrary response strings."""
        def mapping(values):
            return {short: native for native, short in values.items()} if decode else values
        sources, targets, answers = (mapping(values) for values in
                                     (self.sources, self.targets, self.answers))
        def translated(items, references):
            return [references.get(identifier, identifier) for identifier in items]
        payload = interpretation.model_dump(mode="json")
        for proposal in payload["fields"]:
            for key in ("question_source_ids", "context_source_ids"):
                proposal[key] = translated(proposal[key], sources)
            proposal["target_ids"] = translated(proposal["target_ids"], targets)
            proposal["knowledge_ids"] = translated(proposal["knowledge_ids"], answers)
            proposal["option_label_source_ids"] = {
                targets.get(target, target): sources.get(source, source)
                for target, source in proposal["option_label_source_ids"].items()}
            for condition in proposal["conditions"]:
                condition["source_ids"] = translated(condition["source_ids"], sources)
                condition["knowledge_id"] = answers.get(condition["knowledge_id"], condition["knowledge_id"])
            for selection in proposal["choice_selections"]:
                selection["target_id"] = targets.get(selection["target_id"], selection["target_id"])
                selection["knowledge_ids"] = translated(selection["knowledge_ids"], answers)
            if proposal['answer_plan'] is not None:
                for requirement in proposal['answer_plan']['requirements']:
                    requirement['source_ids'] = translated(requirement['source_ids'], sources)
                    requirement['knowledge_ids'] = translated(requirement['knowledge_ids'], answers)
        payload["unresolved_source_ids"] = translated(payload["unresolved_source_ids"], sources)
        return DocumentInterpretation.model_validate(payload)


def decode_mapping(mapping: QuestionMapping, references, *, context_regions=None,
                   source_aliases=None, native_targets=None,
                   inventory=None, offered_source_ids=None) -> FieldInterpretation:
    """Resolve context regions to their offered text; never guess a location.

    The model sometimes cites a row rather than its heading text. Expanding that
    exact observed row is lossless. Question/target references are never coerced,
    and unknown or unoffered regions still fail ordinary reference validation.
    """
    values = mapping.model_dump()
    interpreted = DocumentInterpretation(fields=(FieldInterpretation(**values),))
    decoded = references.interpretation(interpreted, decode=True).fields[0]
    context_regions = context_regions or {}
    native_sources = {short: native for native, short in references.sources.items()}
    aliases = {native_sources.get(alias, alias): native_sources.get(owner, owner)
               for alias, owner in (source_aliases or {}).items()}
    if inventory is not None:
        decoded = resolve_exact_source_text(decoded, inventory, offered_source_ids or (), aliases)
    question = tuple(dict.fromkeys(aliases.get(identifier, identifier) for identifier in decoded.question_source_ids))
    seen = set(question)
    context = []
    for identifier in decoded.context_source_ids:
        for source_id in context_regions.get(identifier, (identifier,)):
            native_id = native_sources.get(source_id, source_id)
            native_id = aliases.get(native_id, native_id)
            if native_id not in seen:
                context.append(native_id)
                seen.add(native_id)
    # A citation of a labelled control's own container adds no new option label.
    # Keep conflicting citations elsewhere: they still fail normal validation.
    labels = {target_id: source_id for target_id, source_id in decoded.option_label_source_ids.items()
              if not (native_targets and target_id in native_targets and native_targets[target_id].label
                      and aliases.get(source_id, source_id) == aliases.get(
                          native_targets[target_id].source_id, native_targets[target_id].source_id))}
    return FieldInterpretation.model_validate({**decoded.model_dump(),
        "question_source_ids": question, "context_source_ids": context, "option_label_source_ids": labels})


def decode_answer(answer: AnswerSelection, mapping: FieldInterpretation, references) -> FieldInterpretation:
    # Mapping is already native. Only translate the answer's typed references.
    merged = FieldInterpretation.model_validate({
        **mapping.model_dump(),
        **answer.model_dump(exclude={"question_id"}),
        "confidence": min(mapping.confidence, answer.confidence),
        "requires_condition": mapping.requires_condition or answer.requires_condition,
    })
    return references.interpretation(DocumentInterpretation(fields=(merged,)), decode=True).fields[0]


def column_context(mapping, inventory, *, answer_type=None):
    """Nearest original text above the selected columns, without guessing roles."""
    if (answer_type or mapping.answer_type) not in {AnswerType.TEXT, AnswerType.MULTILINE_TEXT, AnswerType.DATE, AnswerType.NUMBER}:
        return ()
    selected = {identifier for identifier in mapping.target_ids}
    positions = [dict(target.coordinates) for target in inventory.targets if target.target_id in selected]
    found = {}
    for position in positions:
        column_key = "cell_index" if "table_index" in position else "column_index"
        scope_key = "table_index" if "table_index" in position else "sheet_index"
        if scope_key not in position:
            continue
        candidates = []
        for source in inventory.sources:
            location = dict(source.coordinates)
            if (source.hidden or not source.text.strip() or "cell_paragraph_index" in location
                    or location.get(scope_key) != position[scope_key]
                    or location.get("row_index", -1) >= position["row_index"]):
                continue
            if location[column_key] <= position[column_key] < location[column_key] + source.column_span:
                candidates.append(source)
        candidates.sort(key=lambda source: dict(source.coordinates)["row_index"], reverse=True)
        for source in candidates[:4]:
            found[source.source_id] = source
    return tuple(found.values())
