"""Explicit local plans for shared review/export unit tests.

Declared native plans isolate shared export/revision/attachment unit tests.
Simulated replies also exercise real Assisted preparation without any network
request. Neither fixture selects an answer implicitly or retains Fast selection rules.
"""

import asyncio
import json

from ingestion.docx import extract_docx
from ingestion.xlsx import extract_xlsx_fields
from knowledge.base import compile_knowledge
from models.answers import FieldMatch
from models.questionnaire import FieldApplicability
from questionnaire import service
from tests.agent_fixtures import keep_fixture, request_payload, verify_fixture
from tests.test_discovery import FakeClient, response


def assisted_fixture_client(answers=None):
    """Simulate declared proposals, no correction and explicit test verification.

    Keys are exact observed question texts in that test's document. Values are
    explicit eligible IDs or dictionaries with knowledge_ids/request details.
    This helper supplies no implicit aliases, facts, choices or human approval.
    Its model verification is synthetic and does not establish real accuracy.
    """
    answers = answers or {}

    async def reply(request):
        content = request["messages"][-1]["content"]
        if isinstance(content, list):
            content = content[0]["text"]
        document = json.loads(content)["document"]
        # This fictional responder deliberately handles only the simple layouts
        # used by these shared-service tests. Production does not bind questions.
        # A target's question is the first earlier text in its row; a Word
        # body-paragraph blank uses the paragraph just before it.
        sources = document["text_sources"]
        positions = {identifier: value[1:] for identifier, value in document["source_positions"].items()}
        rows = document["layout"]
        row_of = {target: index for index, row in enumerate(rows) for target in row.get("t", [])}
        fields, grouped = [], {}
        # A large form is proposed in parts; answer only this part's locations.
        offered = set(request["response_format"]["json_schema"]["schema"]["$defs"]
                      ["FieldTargetReference"]["enum"])
        for target in document["locations"]:
            if target["kind"] == "inspection" or target["target_id"] not in offered:
                continue
            grouped.setdefault(row_of[target["target_id"]], []).append(target)
        for row_index, targets in grouped.items():
            controls = [target for target in targets if "checkbox" in target["kind"]
                        or target["kind"] in {"parenthesized_marker", "static_marker"}]
            locations = [controls] if controls else [[target] for target in targets]
            for selected_targets in locations:
                first = selected_targets[0]
                own = sources.get(first["source_id"], "")
                # Exact labels explicitly declared by this test take priority.
                # Other simple left-label rows are returned with no answer.
                question = own if first["kind"] == "label_end" else ""
                question_id = first["source_id"] if question else None
                if question_id is None:
                    target_position = first["coordinates"][1:]
                    earlier = [identifier for identifier in rows[row_index]["s"]
                               if identifier != first["source_id"] and positions[identifier] < target_position]
                    body_paragraph = document["format"] == "DOCX" and len(target_position) == 1
                    if not earlier and body_paragraph and row_index > 0:
                        earlier = rows[row_index - 1]["s"][-1:]
                    for identifier in earlier:
                        text = sources.get(identifier, "")
                        if text and (question_id is None or text in answers):
                            question_id, question = identifier, text
                            if text in answers:
                                break
                if question_id is None:
                    continue
                chosen = answers.get(question, ())
                details = dict(chosen) if isinstance(chosen, dict) else {
                    "knowledge_ids": [chosen] if isinstance(chosen, str) else list(chosen)}
                selected = details.pop("selected_options", {})
                if selected:
                    details["choice_selections"] = [{"target_id": target["target_id"],
                        "knowledge_ids": selected[target["label"]]} for target in selected_targets
                        if target.get("label") in selected]
                    details.setdefault("knowledge_ids", list(dict.fromkeys(
                        identifier for identifiers in selected.values() for identifier in identifiers)))
                meaning = {"kind": "other", "subject_role": "unspecified", "answered_by": "supplier",
                           "contact_role": None, "topic": None, **details.pop("request", {})}
                fields.append({"q": [question_id], "t": [target["target_id"] for target in selected_targets],
                    "a": "multiple_choice" if controls else "text", "mc": 1.0, "ac": 1.0,
                    "m": meaning, **details})
        return response({"fields": fields, "target_decisions": []})

    async def dispatch(request):
        stage = request_payload(request)["stage"]
        handler = {"combined": reply, "correct": keep_fixture, "verify": verify_fixture}[stage]
        return await handler(request)

    # One reply per request, whatever the number of proposal parts.
    return FakeClient([dispatch] * 12)


def prepare_assisted_fixture(request, *, knowledge=None, answers=None):
    """Synchronous convenience for real Assisted integration tests."""
    return asyncio.run(service.prepare_assisted_questionnaire(
        request, knowledge=knowledge, client=assisted_fixture_client(answers)))


def prepare_review_fixture(request, *, knowledge=None, bindings=(), proposal_stub=None):
    """Build a trusted test plan from explicitly supplied native field bindings.

    ``proposal_stub`` is a test stub receiving native fields/candidates, useful when a
    test creates its own layout. It has no default or production answer-selection logic.
    """
    preparation = service._review_preparation(request, knowledge)
    candidates = compile_knowledge(preparation.knowledge, preparation.context)
    conditions = service.resolve_document_conditions(candidates,
        product_selected="product" in preparation.context.roles)
    suffix = preparation.input_path.suffix.lower()
    extraction = None
    if suffix == ".docx":
        extraction = extract_docx(preparation.input_path, conditions)
        fields = list(extraction.fields)
    else:
        fields = extract_xlsx_fields(preparation.input_path, conditions)
    eligible = [field for field in fields
                if field.applicability == FieldApplicability.APPLICABLE
                and field.answer_type in service.MATCHABLE_ANSWER_TYPES]
    matches = [FieldMatch(field_index=index, knowledge_id=identifier, confidence=1)
               for index, identifier in bindings]
    if proposal_stub is not None:
        matches = proposal_stub(fields=eligible, knowledge_candidates=candidates)
    offered = {candidate.id: candidate for candidate in candidates}
    if any(match.knowledge_id is not None and match.knowledge_id not in offered for match in matches):
        raise ValueError("Test binding must select an eligible answer.")
    plan = service._PreparedDocument(
        input_path=preparation.input_path, output_path=preparation.output_path,
        suffix=suffix, fields=fields, eligible=eligible, matches=matches,
        candidates=offered, selections={}, knowledge_count=len(candidates), extraction=extraction,
    )
    return service._complete_preparation(preparation, plan)
