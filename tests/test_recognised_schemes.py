"""A GFSI scheme cannot answer "another certification" beside the document's GFSI question."""

from types import SimpleNamespace
import unittest

from models.knowledge import KnowledgeBase, KnowledgeCandidate, ResolvedCertificate
from models.questionnaire import DocumentField
from questionnaire.answer_checks import other_standard_issue
from tests.test_discovery import demo_knowledge


def brc(recognised=True):
    return KnowledgeCandidate(id="brc", intent_id="brc", label="BRC", category="certifications", questions={},
        response_type="boolean", fact_id="brc", value="Yes",
        certificate=ResolvedCertificate(certificate_id="brc", display_name="BRC", aliases=["BRCGS"],
            kind="certificate", subject_role="manufacturer", active=True,
            recognised_by={"gfsi": ["GFSI"]} if recognised else {}))


def inventory(*texts):
    return SimpleNamespace(targets=[], sources=[SimpleNamespace(source_id=f"s{index}", text=text, hidden=False)
                                                for index, text in enumerate(texts)])


class RecognisedSchemeTests(unittest.TestCase):
    def issue(self, question, document, candidate=None):
        origin = SimpleNamespace(knowledge_ids=("brc",), question_source_ids=("s0",), target_ids=(),
                                 choice_selections=())
        return other_standard_issue(DocumentField(field_index=0, label=question), origin,
                                    {"brc": candidate or brc()}, inventory(question, *document))

    def test_mccormick_another_certification_beside_a_gfsi_question(self):
        gfsi = "Does the facility have GFSI certification?"
        for question in ("Does the facility have another third party Food safety certification(s)?",
                         "Does the facility have an other third party certification(s) pertaining to quality programs?"):
            with self.subTest(question=question):
                self.assertEqual(self.issue(question, [gfsi]), "recognised_scheme_is_not_another")

    def test_allowed_without_a_gfsi_question_or_when_gfsi_schemes_are_asked(self):
        question = "Does the facility have another third party Food safety certification(s)?"
        self.assertIsNone(self.issue(question, ["Is the facility ISO 14001 certified?"]))
        self.assertIsNone(self.issue("Another quality standard recognised by the GFSI:",
                                     ["Does the facility have GFSI certification?"]))
        self.assertIsNone(self.issue(question, ["Does the facility have GFSI certification?"], brc(recognised=False)))

    def test_only_a_recognition_may_list_schemes_and_only_known_ones(self):
        data = demo_knowledge().model_dump(mode="json", by_alias=True)
        data["catalog"]["certificates"] = {
            "gfsi": {"display_name": "GFSI", "kind": "recognition", "recognised_schemes": ["unknown"]}}
        with self.assertRaisesRegex(ValueError, "unknown scheme"):
            KnowledgeBase.model_validate(data)
        data["catalog"]["certificates"] = {
            "ifs": {"display_name": "IFS", "recognised_schemes": ["brc"]}, "brc": {"display_name": "BRC"}}
        with self.assertRaisesRegex(ValueError, "Only a recognition"):
            KnowledgeBase.model_validate(data)


if __name__ == "__main__":
    unittest.main()
