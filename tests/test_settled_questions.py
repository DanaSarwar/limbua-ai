"""Which draft questions the correction step may still change."""

import unittest

from questionnaire.document_agent import settled_question_ids


def question(identifier, *, status="proposed", written=True, findings=(), field_index=0):
    return {"id": identifier, "field_index": field_index, "status": status, "was_written": written,
            "local_findings": [{"reason": "example", "severity": severity} for severity in findings]}


class SettledQuestionTests(unittest.TestCase):
    def test_only_written_answers_without_open_findings_are_locked(self):
        questions = [
            question("F0"),                                   # settled
            question("F1", findings=("advisory",)),           # advice never blocks
            question("F2", findings=("review",)),             # needs attention
            question("F3", findings=("blocking",)),
            question("F4", status="manual_review", written=False),  # held: open
            question("F5", status="not_applicable"),          # written N/A: settled
            question("F6", status="preserved", written=False),
            question("R0", status="manual_review", written=False, field_index=None),
        ]
        self.assertEqual(settled_question_ids(questions), ("F0", "F1", "F5"))



class RequestDetailTests(unittest.TestCase):
    """Large forms must fit the context window: undecided questions are summarised."""

    def full(self, identifier, **extra):
        return {**question(identifier), "mapping": {"t": ["T1"]}, "proposed_value": "Yes", "label": identifier,
                "selected_evidence": [{"reference": "K1", "claims": [{"fact_id": "x"}]}], "requirements": [],
                "context_labels": ["Section"], **extra}

    def test_only_the_requested_questions_keep_their_evidence(self):
        from questionnaire.document_agent import report_with_detail
        report = {"questions": [self.full("F0"), self.full("F1")], "coverage": []}
        shown = report_with_detail(report, {"F1"})
        self.assertTrue(shown["questions"][0]["summarised"])
        self.assertNotIn("selected_evidence", shown["questions"][0])
        self.assertEqual(shown["questions"][0]["mapping"], {"t": ["T1"]})   # placement stays visible
        self.assertEqual(shown["questions"][0]["selected_answer_ids"], ["K1"])  # and the chosen answer
        self.assertEqual(shown["questions"][1], report["questions"][1])
        self.assertIn("summary_note", shown)
        self.assertNotIn("summarised", report["questions"][0])                # the original is not changed

    def test_correction_detail_skips_locked_and_plain_unanswered_questions(self):
        from questionnaire.document_agent import needs_detail_for_correction
        plain = {**question("F2", status="manual_review", written=False), "selected_evidence": [],
                 "local_findings": [{"reason": "no_eligible_knowledge_selected", "severity": "blocking"},
                                    {"reason": "uncertain_mapping_or_answer", "severity": "review"}]}
        flagged = {**plain, "id": "F3", "local_findings": [{"reason": "answer_requirement_plan_missing",
                                                             "severity": "review"}]}
        conflicting = {**self.full("F1"), "local_findings": [{"reason": "named_certificate_answer_conflict",
                                                              "severity": "blocking"}]}
        misplaced = {**self.full("F4"), "local_findings": [{"reason": "overlapping_targets", "severity": "review"}]}
        self.assertFalse(needs_detail_for_correction(self.full("F0"), {"F0"}))
        self.assertTrue(needs_detail_for_correction(conflicting, set()))
        self.assertFalse(needs_detail_for_correction(misplaced, set()))
        self.assertFalse(needs_detail_for_correction(plain, set()))
        self.assertTrue(needs_detail_for_correction(flagged, set()))


if __name__ == "__main__":
    unittest.main()
