"""Readable model context preserves exact facts and dated contact selection."""

from datetime import date
import json
import unittest

from knowledge.base import compile_knowledge, resolve_context
from knowledge.employees import role_intents
from models.knowledge import KnowledgeBase
from questionnaire.assistant_knowledge import prepare_assistant_knowledge
from tests.test_discovery import demo_knowledge


def directory_knowledge():
    document = demo_knowledge().model_dump(mode="json", by_alias=True)
    document["profiles"]["demo"]["roles"]["respondent"] = {"kind": "entity", "id": "demo"}
    for person, name in (("alex", "Alex Example"), ("blair", "Blair Example")):
        document["catalog"]["people"][person] = {"name": name, "organization_id": "demo"}
        for detail, value in (("name", name), ("email", f"{person}@example.invalid"),
                              ("phone", "+49 (0) 123 4567")):
            document["facts"][f"{person}.{detail}"] = {
                **document["facts"]["demo.frequency"],
                "subject": {"kind": "person", "id": person}, "predicate": f"person.{detail}",
                "value": {"type": "text", "data": value},
                "notes": f"Approved {detail} for {name}.",
            }
    for role, person in (("quality", "alex"), ("emergency", "alex"), ("emergency.after_hours", "blair")):
        document["catalog"]["employee_roles"][role] = {"name": role.replace(".", " ")}
        document["intents"].update(role_intents(role, role.replace(".", " "), []))
        document["employee_assignments"][f"current.{role}"] = {
            "role_id": role, "person_id": person, "valid_from": "2026-07-01",
            "attributes": {detail: f"{person}.{detail}" for detail in ("name", "email", "phone")},
        }
    document["employee_assignments"]["old.quality"] = {
        "role_id": "quality", "person_id": "blair", "superseded": True,
        "attributes": {detail: f"blair.{detail}" for detail in ("name", "email", "phone")},
    }
    return KnowledgeBase.model_validate(document)


class AssistantKnowledgeContextTests(unittest.TestCase):
    def snapshot(self, knowledge, *, as_of=date(2026, 10, 17), selections=None):
        context = resolve_context(knowledge, "demo", as_of=as_of, contact_selections=selections)
        return prepare_assistant_knowledge(knowledge, context), context

    def test_existing_qualifications_and_meaning_descriptions_reach_initial_context_exactly(self):
        knowledge = demo_knowledge()
        note = "Applies to the general operation; not a certificate-specific site. " * 30
        knowledge.facts["demo.frequency"].notes = note
        knowledge.facts["demo.frequency"].valid_from = date(2026, 1, 1)
        knowledge.facts["demo.frequency"].valid_until = date(2027, 1, 1)
        knowledge.facts["demo.frequency"].approval.review_due = date(2026, 12, 1)
        description = "Frequency of exercises, not whether a real recall occurred."
        knowledge.intents["recall.frequency"].description = description
        before = knowledge.model_dump_json()
        snapshot, context = self.snapshot(knowledge)
        model = snapshot.context
        answer = next(item for item in model["eligible_answers"] if item["id"] == "recall.frequency")
        self.assertEqual(answer["value"], "Every year")
        self.assertEqual(answer["meaning"]["description"], description)
        details = model["fact_context"][answer["fact_ids"][0]]
        self.assertEqual(details["notes"], note)
        self.assertEqual(details["subject"], {"kind": "entity", "id": "demo"})
        self.assertEqual(details["valid_from"], "2026-01-01")
        self.assertEqual(details["valid_until"], "2027-01-01")
        # An ordinary fact has no update date, so its old review date is not shown to the model.
        self.assertNotIn("review_due", details)
        self.assertEqual(model["reference_names"]["entity"]["demo"]["name"], "Demo Company")
        self.assertEqual([candidate.model_dump() for candidate in snapshot.candidates],
                         [candidate.model_dump() for candidate in compile_knowledge(knowledge, context)])
        self.assertEqual(knowledge.model_dump_json(), before)

    def test_scope_is_preserved_without_promoting_out_of_scope_answers(self):
        raw = demo_knowledge().model_dump(mode="json", by_alias=True)
        raw["catalog"]["customers"]["retail"] = {"name": "Example Customer"}
        raw["facts"]["demo.frequency"]["scope"]["customers"] = ["retail"]
        raw["profiles"]["demo"]["roles"]["customer"] = {"kind": "customer", "id": "retail"}
        knowledge = KnowledgeBase.model_validate(raw)
        snapshot, context = self.snapshot(knowledge)
        model = snapshot.context
        self.assertEqual(model["fact_context"]["demo.frequency"]["scope"], {"customers": ["retail"]})
        self.assertEqual(model["reference_names"]["customer"]["retail"]["name"], "Example Customer")
        context.roles.pop("customer")
        without_customer = prepare_assistant_knowledge(knowledge, context)
        self.assertNotIn("recall.frequency", without_customer.candidate_ids)
        self.assertNotIn("demo.frequency", without_customer.context["fact_context"])
        self.assertIn("demo.frequency", without_customer.canonical.facts)

    def test_contacts_use_explicit_assignments_even_when_numbers_are_equal(self):
        snapshot, _ = self.snapshot(directory_knowledge())
        model = snapshot.context
        contacts = model["current_contacts"]
        self.assertEqual(contacts["quality"]["person_id"], "alex")
        self.assertEqual(contacts["quality"]["assignment_id"], "current.quality")
        self.assertEqual(contacts["emergency"]["person_id"], "alex")
        self.assertEqual(contacts["emergency.after_hours"]["person_id"], "blair")
        self.assertEqual(contacts["emergency.after_hours"]["person_name"], "Blair Example")
        self.assertEqual(contacts["quality"]["valid_from"], "2026-07-01")
        self.assertIsNone(contacts["quality"]["valid_until"])
        self.assertNotIn("contact.quality.phone", contacts["emergency"]["answer_ids"])
        self.assertIn("contact.quality.block", contacts["quality"]["answer_ids"])
        answers = {item["id"]: item for item in model["eligible_answers"]}
        self.assertEqual(answers["contact.quality.phone"]["meaning"]["employee_role"], "quality")
        self.assertEqual(answers["contact.emergency.phone"]["meaning"]["employee_role"], "emergency")
        self.assertNotIn("old.quality", json.dumps(contacts))

    def test_compound_answers_keep_each_components_qualifications_once(self):
        snapshot, _ = self.snapshot(directory_knowledge())
        model = snapshot.context
        block = next(item for item in model["eligible_answers"] if item["id"] == "contact.quality.block")
        self.assertCountEqual(block["meaning"]["predicates"], ["person.name", "person.email", "person.phone"])
        for fid in block["fact_ids"]:
            self.assertIn("notes", model["fact_context"][fid])
        # Alex's two responsibilities reuse the same fact context without
        # collapsing their different answer categories.
        self.assertEqual(list(model["fact_context"]).count("alex.phone"), 1)
        self.assertIn("contact.quality.phone", snapshot.candidate_ids)
        self.assertIn("contact.emergency.phone", snapshot.candidate_ids)

    def test_cleared_future_or_unavailable_contact_details_stay_unavailable(self):
        knowledge = directory_knowledge()
        snapshot, _ = self.snapshot(knowledge, as_of=date(2026, 6, 30))
        self.assertFalse(snapshot.context["current_contacts"])
        snapshot, _ = self.snapshot(knowledge, selections={"quality": ""})
        self.assertNotIn("quality", snapshot.context["current_contacts"])
        self.assertNotIn("contact.quality.email", snapshot.candidate_ids)
        knowledge.facts["alex.email"].sensitivity = "restricted"
        snapshot, _ = self.snapshot(knowledge)
        model = snapshot.context
        self.assertNotIn("email", model["current_contacts"]["quality"]["detail_fact_ids"])
        self.assertNotIn("contact.quality.email", snapshot.candidate_ids)
        self.assertNotIn("alex.email", model["fact_context"])
        self.assertIn("alex.email", snapshot.canonical.facts)
