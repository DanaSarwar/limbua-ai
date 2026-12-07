"""Step 3 of learning: one model request says what each change means.

Only the positions the employee changed are sent, with their question, the
engine's answer and the facts it used, the employee's answer and note, the run's
companies and products, and a compact index of every question meaning (labels,
no values). The model proposes; Python checks every proposal in step 4.
"""

import json

from knowledge.base import format_fact_value
from models.learning import AppliesTo, LearningAction, LearningProposal, NewMeaning

LEARNING_REPLY_TOKENS = 6000
MAX_TEXT = 500
NEW_MEANING_TYPES = ("text", "boolean", "number")

LEARNING_PROMPT = """An employee of the company reviewed a supplier questionnaire that the engine had filled
from the company's Knowledge, changed some answers and exported it. For every change decide
what it means for Knowledge. Knowledge is reused for every future questionnaire, so
only lasting company facts may be saved.

Actions:
- save_fact: the employee's answer is a lasting fact that answers one of the known
  meanings. Give meaning_id and value.
- new_meaning: a lasting fact, but no known meaning fits. Describe a general meaning
  (label without customer or form names), its topic, whose answer it is
  (subject_role) and its response_type. Give value.
- only_this_questionnaire: true only for this form: order or article numbers, dates,
  "as stated in the order confirmation", N/A, wording a customer asked for, or
  anything you are unsure about.
- contact_swap: a contact question where the employee chose another colleague
  than the engine did. Responsibilities move between colleagues; this is not learned.
- attachment_reference: the answer only points to an attached document ("PROVIDED",
  "see attachment", "siehe Anlage", "on request"). The description in Knowledge stays.

Rules:
- value is copied from the employee's answer, never invented or completed. For a
  yes/no meaning give exactly "Yes" or "No"; for a number give the number as written.
- applies_to: "company" for the company or factory as a whole (default);
  "product" when the answer is a property of one product (composition, allergens,
  shelf life, packaging), with product_id; "customer" only when the answer is an
  agreement with this customer.
- The employee's note, when present, explains the change. Follow it.
- save_fact only when the meaning asks exactly what the question asks. A related topic
  is not enough: a mock recall drill is not a recall, a pest control supervisor is not
  the pest control company.
- A Yes/No answer belongs to a yes/no meaning. When only a description meaning exists,
  propose a new yes/no meaning instead of saving "Yes" as the description.
- When in doubt choose only_this_questionnaire. A missed fact is better than a wrong one.
- reason: one short sentence the employee will read."""


def meaning_index(knowledge) -> dict[str, list[str]]:
    """Every meaning as [label, whose answer, predicate, response type]: no values."""
    return {identifier: [intent.label, intent.selector.subject_role, intent.selector.predicate, intent.response_type]
            for identifier, intent in knowledge.intents.items() if not intent.selector.employee_role}


def learning_payload(changes, knowledge, roles, notes=None) -> dict:
    """The request body: the run, the meaning index and the numbered changes.

    ``roles`` are the run's ``(role, kind, id)`` triples; ``notes`` maps a change
    ID to the employee's explanation.
    """
    notes = notes or {}
    run = {"roles": {role: _catalog_name(knowledge, kind, identifier) for role, kind, identifier in roles},
           "products": {identifier: _catalog_name(knowledge, kind, identifier)
                        for role, kind, identifier in roles if kind == "product"}}
    items = []
    for change_id, change in changes.items():
        item = {"id": change_id, "question": change.question, "control": change.kind,
                "change": change.change.value, "engine_answer": change.engine_answer,
                "employee_answer": change.final_answer,
                "engine_facts": [_fact_summary(knowledge, fact_id) for fact_id in change.fact_ids
                                 if fact_id in knowledge.facts]}
        if notes.get(change_id):
            item["employee_note"] = notes[change_id]
        items.append(item)
    return {"run": run, "topics": sorted(knowledge.catalog.topics), "meanings": meaning_index(knowledge),
            "changes": items}


def _enum(values) -> dict:
    return {"type": "string", "enum": sorted(values) or ["none"]}


def _nullable(schema) -> dict:
    return {"anyOf": [{"type": "null"}, schema]}


def proposal_format(change_ids, meaning_ids, topics, product_ids, subject_roles) -> dict:
    """The reply shape; every ID is limited to the ones that exist for this export."""
    new_meaning = {"type": "object", "additionalProperties": False,
                   "required": ["label", "topic", "subject_role", "response_type"],
                   "properties": {"label": {"type": "string", "maxLength": 120}, "topic": _enum(topics),
                                  "subject_role": _enum(subject_roles), "response_type": _enum(NEW_MEANING_TYPES)}}
    item = {"type": "object", "additionalProperties": False,
            "required": ["id", "action", "reason", "meaning_id", "new_meaning", "value", "applies_to", "product_id"],
            "properties": {"id": _enum(change_ids), "action": _enum(action.value for action in LearningAction),
                           "reason": {"type": "string", "maxLength": 200},
                           "meaning_id": _nullable(_enum(meaning_ids)), "new_meaning": _nullable(new_meaning),
                           "value": _nullable({"type": "string", "maxLength": MAX_TEXT}),
                           "applies_to": _enum(scope.value for scope in AppliesTo),
                           "product_id": _nullable(_enum(product_ids))}}
    return {"type": "json_schema", "json_schema": {"name": "learning_proposals", "strict": True, "schema": {
        "type": "object", "additionalProperties": False, "required": ["changes"],
        "properties": {"changes": {"type": "array", "maxItems": len(change_ids), "items": item}}}}}


def parse_proposals(reply_text, *, change_ids, knowledge, product_ids) -> tuple[list[LearningProposal], list[str]]:
    """Typed proposals for known changes; anything malformed is dropped with an issue."""
    try:
        data = json.loads(reply_text)
    except (TypeError, ValueError):
        return [], ["learning_reply_unreadable"]
    proposals, issues, seen = [], [], set()
    for item in data.get("changes", []) if isinstance(data, dict) else []:
        try:
            proposal = _proposal(item, knowledge, product_ids)
        except (KeyError, TypeError, ValueError):
            issues.append("learning_proposal_malformed")
            continue
        if proposal.change_id not in change_ids or proposal.change_id in seen:
            issues.append("learning_proposal_unknown_change")
            continue
        seen.add(proposal.change_id)
        proposals.append(proposal)
    issues.extend(f"learning_no_proposal.{change_id}" for change_id in change_ids if change_id not in seen)
    return proposals, issues


async def understand_changes(changes, *, knowledge, roles, client, configuration, notes=None, timeout=120):
    """One request for all learnable changes of one export."""
    from questionnaire.model_request import request_model
    if not changes:
        return [], []
    payload = learning_payload(changes, knowledge, roles, notes)
    product_ids = set(payload["run"]["products"])
    subject_roles = {role for role, _, _ in roles} | {"product"}
    reply = await request_model(
        client=client, configuration=configuration,
        messages=[{"role": "system", "content": LEARNING_PROMPT},
                  {"role": "user", "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}]}],
        response_format=proposal_format(set(changes), set(payload["meanings"]), set(payload["topics"]),
                                        product_ids, subject_roles),
        timeout=timeout, max_tokens=LEARNING_REPLY_TOKENS, allow_partial=False)
    if reply.text is None:
        return [], ["learning_request_failed", *((reply.reason,) if reply.reason else ())]
    return parse_proposals(reply.text, change_ids=set(changes), knowledge=knowledge, product_ids=product_ids)


def _proposal(item, knowledge, product_ids) -> LearningProposal:
    meaning_id = item.get("meaning_id")
    if meaning_id is not None and meaning_id not in knowledge.intents:
        raise ValueError("unknown meaning")
    product_id = item.get("product_id")
    if product_id is not None and product_id not in product_ids:
        raise ValueError("product not in this run")
    new_meaning = item.get("new_meaning")
    return LearningProposal(
        change_id=item["id"], action=LearningAction(item["action"]), reason=str(item.get("reason") or "")[:200],
        meaning_id=meaning_id, new_meaning=NewMeaning(**new_meaning) if new_meaning else None,
        value=(item.get("value") or None), applies_to=AppliesTo(item.get("applies_to", "company")),
        product_id=product_id)


def _catalog_name(knowledge, kind, identifier) -> str:
    collection = {"entity": "entities", "site": "sites", "product": "products", "customer": "customers",
                  "market": "markets", "person": "people"}.get(kind)
    item = getattr(knowledge.catalog, collection, {}).get(identifier) if collection else None
    return getattr(item, "name", identifier)


def _fact_summary(knowledge, fact_id) -> dict:
    fact = knowledge.facts[fact_id]
    summary = {"predicate": fact.predicate, "value": format_fact_value(fact.value, "en")}
    scope = fact.scope.model_dump(exclude_defaults=True)
    if scope:
        summary["scope"] = scope
    return summary
