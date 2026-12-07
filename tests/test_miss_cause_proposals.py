"""The engine trace keeps what the model proposed, so refused answers can be judged later."""

import json
from types import SimpleNamespace
from unittest import TestCase

from evaluation.miss_causes import _model_proposals


class ModelProposalTraceTests(TestCase):
    def test_proposals_are_matched_to_fields_by_their_locations(self):
        interpretation = {"fields": [{
            "target_ids": ["t2", "t1"], "knowledge_ids": ["receiving.checks"],
            "request": {"kind": "status", "subject_role": "manufacturer"},
            "choice_selections": [{"target_id": "t1", "knowledge_ids": ["receiving.checks"]}],
            "answer_plan": {"operation": "all", "requirements": [
                {"quote": "inspected", "expected": True, "knowledge_ids": ["receiving.checks"]}]},
        }, {"target_ids": ["unknown"], "knowledge_ids": []}]}
        plan = SimpleNamespace(
            interpretation_json=json.dumps(interpretation),
            native_targets={7: ("t1", "t2")},
            candidates={"receiving.checks": SimpleNamespace(value="Incoming goods are checked.")})
        proposal = _model_proposals(plan)[7]
        self.assertEqual(proposal["request"], {"kind": "status", "subject_role": "manufacturer"})
        self.assertEqual(proposal["answers"], [{"id": "receiving.checks", "value": "Incoming goods are checked."}])
        self.assertEqual(proposal["choices"][0]["target"], "t1")
        self.assertEqual(proposal["requirements"][0]["expected"], True)
        self.assertEqual(list(_model_proposals(plan)), [7])

    def test_a_plan_without_interpretation_has_no_proposals(self):
        self.assertEqual(_model_proposals(SimpleNamespace(interpretation_json=None)), {})
