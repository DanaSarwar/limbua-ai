import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from docx import Document
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls
from pydantic import ValidationError

import ingestion.docx.parser as docx_parser_module
from ingestion.docx.package import open_docx_document
from ingestion.docx import (
    extract_docx,
    extract_docx_control_fields,
    extract_docx_field_candidates,
    extract_docx_fields,
    extract_table_cells,
    format_table_structure,
)
from models.questionnaire import (
    AnswerType,
    DocumentCell,
    DocumentField,
    FieldApplicability,
    OptionControlKind,
)


def add_checkbox(paragraph, label: str, checked: bool = False) -> None:
    """Add one minimal Word checkbox content control to a test paragraph."""
    checked_value = "1" if checked else "0"
    checkbox_mark = "☒" if checked else "☐"
    checkbox = parse_xml(
        f"""
        <w:sdt {nsdecls('w', 'w14')}>
          <w:sdtPr>
            <w14:checkbox>
              <w14:checked w14:val="{checked_value}"/>
            </w14:checkbox>
          </w:sdtPr>
          <w:sdtContent>
            <w:r><w:t>{checkbox_mark}</w:t></w:r>
          </w:sdtContent>
        </w:sdt>
        """
    )
    paragraph._p.append(checkbox)
    paragraph.add_run(f" {label} ")


def add_legacy_checkbox(paragraph, label: str, checked: bool = False) -> None:
    """Add one old Word FORMCHECKBOX field to a test paragraph."""
    checked_value = "1" if checked else "0"
    fragment = parse_xml(
        f"""
        <w:p {nsdecls('w')}>
          <w:r>
            <w:fldChar w:fldCharType="begin">
              <w:ffData>
                <w:name w:val="LegacyCheckbox"/>
                <w:enabled/>
                <w:checkBox><w:checked w:val="{checked_value}"/></w:checkBox>
              </w:ffData>
            </w:fldChar>
          </w:r>
          <w:r><w:instrText xml:space="preserve"> FORMCHECKBOX </w:instrText></w:r>
          <w:r><w:fldChar w:fldCharType="separate"/></w:r>
          <w:r><w:t xml:space="preserve"> {label} </w:t></w:r>
          <w:r><w:fldChar w:fldCharType="end"/></w:r>
        </w:p>
        """
    )
    for child in list(fragment):
        paragraph._p.append(child)


class DocxParserTests(unittest.TestCase):
    def test_formatting_runs_do_not_split_words_but_real_breaks_keep_separators(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "formatted-questions.docx"
            document = Document()
            table = document.add_table(rows=2, cols=2)
            question = table.cell(0, 0).paragraphs[0]
            question.add_run("5")
            question.add_run("8 Is the trace").bold = True
            question._p.append(parse_xml(f"""
                <w:sdt {nsdecls('w')}><w:sdtContent>
                  <w:r><w:t>ability</w:t></w:r>
                </w:sdtContent></w:sdt>
            """))
            question.add_run(" system checked")
            question.add_run().add_tab()
            question.add_run("regularly?").italic = True
            add_checkbox(table.cell(0, 1).paragraphs[0], "Yes")
            add_checkbox(table.cell(0, 1).paragraphs[0], "No")
            detail = table.cell(1, 0).paragraphs[0]
            detail.add_run("Please describe")
            detail.add_run().add_break()
            detail.add_run("the measures")
            table.cell(1, 0).add_paragraph("taken:")
            document.save(source)
            original = source.read_bytes()
            extraction = extract_docx(source)
            self.assertEqual(source.read_bytes(), original)
        status = extraction.choice_fields[0]
        followup = extraction.text_fields[0]
        self.assertEqual(status.label, "58 Is the traceability system checked regularly?")
        self.assertEqual(" ".join(followup.label.split()), "Please describe the measures taken:")
        self.assertIn(f"Previous controlled question: {status.label}", followup.context_labels)

    def test_invoice_recipient_is_separate_from_native_delivery_choice(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            source = Path(temporary_directory) / "invoice.docx"
            document = Document()
            table = document.add_table(rows=3, cols=2)
            table.cell(0, 0).text = "Rechnungsversand / invoicing:"
            delivery = table.cell(0, 1)
            add_checkbox(delivery.paragraphs[0], "per E-Mail / by e-mail")
            delivery.paragraphs[0].add_run("an / to: ")
            add_checkbox(delivery.add_paragraph(), "per Post / by mail")
            table.cell(1, 0).text = "Contact preference"
            unrelated = table.cell(1, 1)
            add_checkbox(unrelated.paragraphs[0], "per E-Mail / by e-mail")
            unrelated.paragraphs[0].add_run("to: ")
            add_checkbox(unrelated.add_paragraph(), "per Post / by mail")
            table.cell(2, 0).text = "Invoice note"
            email_only = table.cell(2, 1).paragraphs[0]
            add_checkbox(email_only, "per E-Mail / by e-mail")
            email_only.add_run("to: ")
            document.save(source)

            extraction = extract_docx(source)

        recipients = [field for field in extraction.text_fields
                      if field.label == "Invoice recipient email"]
        self.assertEqual(len(recipients), 1)
        self.assertEqual((recipients[0].table_index, recipients[0].row_index,
                          recipients[0].cell_index, recipients[0].cell_paragraph_index),
                         (0, 0, 1, 0))

    def test_extracts_legacy_form_checkbox_group(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            table = document.add_table(rows=1, cols=2)
            table.cell(0, 0).text = "Business type"
            paragraph = table.cell(0, 1).paragraphs[0]
            add_legacy_checkbox(paragraph, "Production")
            add_legacy_checkbox(paragraph, "Distribution", checked=True)
            document.save(input_path)

            fields = extract_docx_control_fields(input_path)

        self.assertEqual(len(fields), 1)
        self.assertEqual(fields[0].answer_type, AnswerType.MULTIPLE_CHOICE)
        self.assertEqual(
            [option.label for option in fields[0].options],
            ["Production", "Distribution"],
        )
        self.assertEqual(
            {option.control_kind for option in fields[0].options},
            {OptionControlKind.LEGACY_FORM_CHECKBOX},
        )
        self.assertEqual(
            [option.current_selected for option in fields[0].options],
            [False, True],
        )

    def test_extracts_parallel_bilingual_fields_into_separate_cells(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            table = document.add_table(rows=1, cols=4)
            label_cell = table.cell(0, 0).merge(table.cell(0, 1))
            label_cell.text = "PLZ, Ort / Zip Code, City:"
            document.save(input_path)

            fields = extract_docx_fields(input_path)

        self.assertEqual(
            [(field.label, field.cell_index) for field in fields],
            [("PLZ / Zip Code", 2), ("Ort / City", 3)],
        )

    def test_extracts_supplier_signoff_values_above_the_label_line(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            table = document.add_table(rows=2, cols=8)
            table.cell(0, 0).merge(table.cell(0, 2))
            table.cell(0, 3).merge(table.cell(0, 5))
            table.cell(0, 6).merge(table.cell(0, 7))
            table.cell(1, 0).merge(table.cell(1, 1)).text = (
                "Ort, Datum / place, date"
            )
            table.cell(1, 2).merge(table.cell(1, 4)).text = (
                "Position, Name / position, name"
            )
            table.cell(1, 5).merge(table.cell(1, 7)).text = (
                "Signatur, Stempel / signature, stamp"
            )
            document.add_paragraph("Reviewed by customer")
            customer_table = document.add_table(rows=2, cols=2)
            customer_table.cell(1, 0).text = "Place, date"
            customer_table.cell(1, 1).text = "Signature"
            document.save(input_path)

            fields = extract_docx_fields(input_path)

        self.assertEqual(
            [
                (field.label, field.table_index, field.row_index, field.cell_index)
                for field in fields
            ],
            [
                ("Ort, Datum / place, date", 0, 0, 0),
                ("Position, Name / position, name", 0, 0, 3),
            ],
        )
        self.assertTrue(all("signature section" in field.context_labels[-1]
                            for field in fields))

    def test_shared_extraction_opens_once_and_preserves_field_indexes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            table = document.add_table(rows=2, cols=2)
            table.cell(0, 0).text = "Company Name"
            table.cell(1, 0).text = "Is allergen control implemented?"
            option_paragraph = table.cell(1, 1).paragraphs[0]
            add_checkbox(option_paragraph, "Yes")
            add_checkbox(option_paragraph, "No")
            document.save(input_path)

            with patch.object(
                    docx_parser_module,
                    "open_docx_document",
                    wraps=open_docx_document,
            ) as mocked_open:
                extraction = extract_docx(input_path)

        self.assertEqual(mocked_open.call_count, 1)
        self.assertEqual(
            [field.field_index for field in extraction.text_fields],
            [0],
        )
        self.assertEqual(
            [field.field_index for field in extraction.choice_fields],
            [1],
        )
        self.assertEqual(extraction.fields[0].label, "Company Name")
        self.assertEqual(
            extraction.fields[1].label,
            "Is allergen control implemented?",
        )

    def test_extracts_table_field_candidates(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            table = document.add_table(rows=2, cols=2)
            table.cell(0, 0).text = "Company Name"
            table.cell(1, 0).text = "Existing answer"
            table.cell(1, 1).text = "Keep this"
            document.save(input_path)

            fields = extract_docx_fields(input_path)

        self.assertEqual(
            [field.model_dump() for field in fields],
            [
                {
                    "field_index": 0,
                    "label": "Company Name",
                    "current_value": None,
                    "context_labels": [],
                    "write_prefix": None,
                    "text_span": None,
                    "answer_type": AnswerType.TEXT,
                    "options": [],
                    "applicability": FieldApplicability.APPLICABLE,
                    "applicability_reason": None,
                    "table_index": 0,
                    "paragraph_index": None,
                    "cell_paragraph_index": None,
                    "form_field_index": None,  # only set for old Word input boxes
                    "content_control_index": None,  # only set for Word content controls
                    "sheet_index": None,
                    "row_index": 0,
                    "cell_index": 1,
                    "column_index": None,
                }
            ],
        )

    def test_extracts_question_followed_by_blank_paragraph(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            document.add_paragraph("What is the company name?")
            document.add_paragraph("")
            document.add_paragraph("Background information")
            document.add_paragraph("")
            document.save(input_path)

            fields = extract_docx_fields(input_path)

        self.assertEqual(len(fields), 1)
        self.assertEqual(fields[0].label, "What is the company name?")
        self.assertEqual(fields[0].paragraph_index, 1)

    def test_separates_broad_heading_candidate_from_safe_fields(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            document.add_paragraph("General company information:")
            document.add_paragraph("")
            table = document.add_table(rows=1, cols=2)
            table.cell(0, 0).text = "Company name"
            document.save(input_path)

            candidates = extract_docx_field_candidates(input_path)
            safe_fields = extract_docx_fields(input_path)

        self.assertEqual(
            [field.label for field in candidates],
            ["Company name", "General company information:"],
        )
        self.assertEqual(
            [field.label for field in safe_fields],
            ["Company name"],
        )

    def test_keeps_compound_written_question_before_related_table(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            document.add_paragraph(
                "Has an analysis been completed? If so, what was found?:"
            )
            document.add_paragraph("")
            document.add_table(rows=1, cols=2)
            document.save(input_path)

            fields = extract_docx_fields(input_path)

        self.assertEqual(len(fields), 1)
        self.assertEqual(fields[0].paragraph_index, 1)

    def test_adds_section_and_contact_group_context_to_table_fields(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            section = "Contact in case of emergency or recall:"
            document.add_paragraph(section)
            document.add_paragraph("")
            table = document.add_table(rows=4, cols=4)
            table.cell(0, 0).text = "First contact person:"
            table.cell(1, 0).text = "Phone number:"
            table.cell(1, 2).text = "E-mail:"
            table.cell(2, 0).text = "Second contact person:"
            table.cell(3, 0).text = "Phone number:"
            table.cell(3, 2).text = "E-mail:"
            document.save(input_path)

            fields = extract_docx_fields(input_path)

        self.assertEqual(
            [field.label for field in fields],
            [
                "First contact person:",
                "Phone number:",
                "E-mail:",
                "Second contact person:",
                "Phone number:",
                "E-mail:",
            ],
        )
        self.assertEqual(fields[0].context_labels, [section])
        self.assertEqual(
            fields[1].context_labels,
            [section, "First contact person:"],
        )
        self.assertEqual(
            fields[2].context_labels,
            [section, "First contact person:"],
        )
        self.assertEqual(fields[3].context_labels, [section])
        self.assertEqual(
            fields[4].context_labels,
            [section, "Second contact person:"],
        )
        self.assertEqual(
            fields[5].context_labels,
            [section, "Second contact person:"],
        )

    def test_extracts_repeated_contact_grid_columns_with_row_context(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            table = document.add_table(rows=10, cols=4)

            crisis_heading = table.cell(0, 0).merge(table.cell(0, 3))
            crisis_heading.text = (
                "Contact details in case of crisis/emergency"
            )
            for column_index, label in enumerate(
                    ("Position", "Name", "Telefon / Telephone", "E-Mail")
            ):
                table.cell(1, column_index).text = label

            contact_24h = table.cell(4, 0).merge(table.cell(4, 3))
            contact_24h.text = "24h Kontakt / 24h contact"

            representatives = table.cell(6, 0).merge(table.cell(6, 3))
            representatives.text = "Responsible Representatives"
            for column_index, label in enumerate(
                    ("Position", "Name", "Telephone", "E-mail")
            ):
                table.cell(7, column_index).text = label
            table.cell(8, 0).text = "Quality Management"

            table.cell(9, 0).text = "Short company description"
            table.cell(9, 1).merge(table.cell(9, 3)).text = ""
            document.save(input_path)

            fields = extract_docx_fields(input_path)

        fields_by_row = {
            row_index: [
                field for field in fields if field.row_index == row_index
            ]
            for row_index in (2, 3, 5, 8, 9)
        }
        self.assertEqual(
            [field.label for field in fields_by_row[2]],
            ["Position", "Name", "Telefon / Telephone", "E-Mail"],
        )
        self.assertEqual(
            fields_by_row[2][0].context_labels,
            [
                "Contact details in case of crisis/emergency",
                "Primary contact row",
            ],
        )
        self.assertEqual(
            fields_by_row[3][0].context_labels,
            [
                "Contact details in case of crisis/emergency",
                "Secondary contact row",
            ],
        )
        self.assertEqual(
            [field.label for field in fields_by_row[5]],
            ["Position", "Name", "Telefon / Telephone", "E-Mail"],
        )
        self.assertEqual(
            fields_by_row[5][0].context_labels,
            ["24h Kontakt / 24h contact", "Primary contact row"],
        )
        self.assertEqual(
            [field.label for field in fields_by_row[8]],
            ["Name", "Telephone", "E-mail"],
        )
        self.assertEqual(
            fields_by_row[8][0].context_labels,
            ["Responsible Representatives", "Quality Management"],
        )
        self.assertEqual(
            [field.label for field in fields_by_row[9]],
            ["Short company description"],
        )

    def test_does_not_infer_a_grid_from_unrelated_column_headers(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            table = document.add_table(rows=2, cols=3)
            for column_index, label in enumerate(
                    ("Product", "Packaging", "Quantity")
            ):
                table.cell(0, column_index).text = label
            document.save(input_path)

            fields = extract_docx_fields(input_path)

        self.assertEqual(fields, [])

    def test_contact_grid_context_does_not_copy_existing_answers(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            table = document.add_table(rows=3, cols=4)
            heading = table.cell(0, 0).merge(table.cell(0, 3))
            heading.text = "Emergency contacts"
            for column_index, label in enumerate(
                    ("Position", "Name", "Telephone", "E-mail")
            ):
                table.cell(1, column_index).text = label
            table.cell(2, 1).text = "Existing contact name"
            document.save(input_path)

            fields = extract_docx_fields(input_path)

        self.assertEqual(
            [field.label for field in fields],
            ["Position", "Telephone", "E-mail"],
        )
        self.assertTrue(
            all(
                "Existing contact name" not in field.context_labels
                for field in fields
            )
        )

    def test_marks_explicitly_conditional_section_as_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            document.add_paragraph("Complete Part B if certification applies.")
            document.add_paragraph("Part A")
            part_a = document.add_table(rows=1, cols=2)
            part_a.cell(0, 0).text = "Company name"
            document.add_paragraph("Part B")
            part_b = document.add_table(rows=1, cols=2)
            part_b.cell(0, 0).text = "Certificate number"
            document.save(input_path)

            fields = extract_docx_fields(input_path)

        self.assertEqual(
            [field.applicability for field in fields],
            [FieldApplicability.APPLICABLE, FieldApplicability.UNKNOWN],
        )
        self.assertIsNone(fields[0].applicability_reason)
        self.assertIn("Complete Part B if", fields[1].applicability_reason or "")

    def test_resolves_gfsi_part_b_and_part_c_from_approved_condition(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            document.add_paragraph(
                "Complete Part B if you are GFSI certified for food safety."
            )
            document.add_paragraph(
                "Complete Part C if you are not GFSI certified for food safety."
            )
            document.add_paragraph("Part A")
            part_a = document.add_table(rows=1, cols=2)
            part_a.cell(0, 0).text = "Company name"
            document.add_paragraph("Part B")
            part_b = document.add_table(rows=1, cols=2)
            part_b.cell(0, 0).text = "Certified question"
            document.add_paragraph("Part C")
            part_c = document.add_table(rows=1, cols=2)
            part_c.cell(0, 0).text = "Non-certified question"
            document.save(input_path)

            certified_fields = extract_docx_fields(
                input_path,
                {"gfsi_certified": True},
            )
            non_certified_fields = extract_docx_fields(
                input_path,
                {"gfsi_certified": False},
            )

        self.assertEqual(
            [field.applicability for field in certified_fields],
            [
                FieldApplicability.APPLICABLE,
                FieldApplicability.APPLICABLE,
                FieldApplicability.NOT_APPLICABLE,
            ],
        )
        self.assertEqual(
            [field.applicability for field in non_certified_fields],
            [
                FieldApplicability.APPLICABLE,
                FieldApplicability.NOT_APPLICABLE,
                FieldApplicability.APPLICABLE,
            ],
        )

    def test_skips_an_explicit_numbered_range_when_certificate_is_valid(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            table = document.add_table(rows=4, cols=3)
            instruction = table.cell(0, 0).merge(table.cell(0, 2))
            instruction.text = (
                "Only complete points 14-26 if you do not have a valid "
                "certificate as described in point 3."
            )
            for row_index, number in enumerate(("14", "1 5", "27"), start=1):
                table.cell(row_index, 0).text = number
                table.cell(row_index, 1).text = "Documented procedure?"
                paragraph = table.cell(row_index, 2).paragraphs[0]
                add_checkbox(paragraph, "Yes")
                add_checkbox(paragraph, "No")
            document.save(input_path)

            certified_fields = extract_docx_control_fields(
                input_path,
                condition_values={"gfsi_certified": True},
            )
            uncertified_fields = extract_docx_control_fields(
                input_path,
                condition_values={"gfsi_certified": False},
            )

        self.assertEqual(
            [field.applicability for field in certified_fields],
            [
                FieldApplicability.NOT_APPLICABLE,
                FieldApplicability.NOT_APPLICABLE,
                FieldApplicability.APPLICABLE,
            ],
        )
        self.assertEqual(
            [field.applicability for field in uncertified_fields],
            [
                FieldApplicability.APPLICABLE,
                FieldApplicability.APPLICABLE,
                FieldApplicability.APPLICABLE,
            ],
        )

    def test_skips_remainder_when_gfsi_certificate_is_confirmed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            company_table = document.add_table(rows=1, cols=2)
            company_table.cell(0, 0).text = "Company name"
            document.add_paragraph(
                "If you have a certificate recognized by GFSI or you are a "
                "farm there is no need to complete the rest of the form."
            )
            audit_table = document.add_table(rows=1, cols=2)
            audit_table.cell(0, 0).text = "Is an HACCP system implemented?"
            document.save(input_path)

            certified_fields = extract_docx_fields(
                input_path,
                {"gfsi_certified": True},
            )
            unresolved_farm_fields = extract_docx_fields(
                input_path,
                {"gfsi_certified": False},
            )
            non_farm_fields = extract_docx_fields(
                input_path,
                {"gfsi_certified": False, "supplier_is_farm": False},
            )

        self.assertEqual(
            [field.applicability for field in certified_fields],
            [FieldApplicability.APPLICABLE, FieldApplicability.NOT_APPLICABLE],
        )
        self.assertEqual(
            [field.applicability for field in unresolved_farm_fields],
            [FieldApplicability.APPLICABLE, FieldApplicability.APPLICABLE],
        )
        self.assertEqual(
            [field.applicability for field in non_farm_fields],
            [FieldApplicability.APPLICABLE, FieldApplicability.APPLICABLE],
        )
        self.assertIn(
            "no need to complete the rest",
            certified_fields[1].applicability_reason or "",
        )

    def test_recognizes_signature_and_date_as_non_default_types(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            table = document.add_table(rows=2, cols=2)
            table.cell(0, 0).text = "Date:"
            table.cell(1, 0).text = "Authorized signature:"
            document.save(input_path)

            fields = extract_docx_fields(input_path)

        self.assertEqual(
            [field.answer_type for field in fields],
            [AnswerType.DATE, AnswerType.SIGNATURE],
        )

    def test_date_word_inside_a_question_does_not_make_it_a_date_field(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            table = document.add_table(rows=3, cols=2)
            table.cell(0, 0).text = "Fill date"
            table.cell(1, 0).text = (
                "Last recall (what product, reason, date)"
            )
            table.cell(2, 0).text = (
                "Do cleaning agents have up-to-date safety data sheets?"
            )
            document.save(input_path)

            fields = extract_docx_fields(input_path)

        self.assertEqual(
            [field.answer_type for field in fields],
            [AnswerType.DATE, AnswerType.MANUAL_ONLY, AnswerType.TEXT],
        )

    def test_extracts_yes_no_and_comment_below_compound_headers(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            table = document.add_table(rows=2, cols=3)
            question = table.cell(0, 0).merge(table.cell(1, 0))
            question.text = "Do you have a certificate recognized by GFSI?"
            table.cell(0, 1).text = "YES / NO"
            table.cell(0, 2).text = "COMMENT"
            document.save(input_path)

            fields = extract_docx_fields(input_path)

        self.assertEqual(len(fields), 2)
        self.assertEqual(
            [(field.row_index, field.cell_index) for field in fields],
            [(1, 1), (1, 2)],
        )
        self.assertIn("recognized by GFSI", fields[0].label)
        self.assertEqual(fields[1].label, "COMMENT")
        self.assertEqual(fields[1].context_labels, [fields[0].label])

    def test_existing_fields_default_to_text_without_options(self) -> None:
        field = DocumentField(field_index=0, label="Company Name")

        self.assertEqual(field.answer_type, AnswerType.TEXT)
        self.assertEqual(field.options, [])

    def test_extracts_yes_no_checkbox_group_from_table(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            table = document.add_table(rows=1, cols=2)
            table.cell(0, 0).text = "Is BRC certification current?"
            option_paragraph = table.cell(0, 1).paragraphs[0]
            add_checkbox(option_paragraph, "Yes", checked=True)
            add_checkbox(option_paragraph, "No")
            document.save(input_path)

            fields = extract_docx_control_fields(input_path, start_index=4)

        self.assertEqual(len(fields), 1)
        self.assertEqual(fields[0].field_index, 4)
        self.assertEqual(fields[0].label, "Is BRC certification current?")
        self.assertEqual(fields[0].answer_type, AnswerType.SINGLE_CHOICE)
        self.assertEqual(
            [option.label for option in fields[0].options],
            ["Yes", "No"],
        )
        self.assertEqual(
            [option.current_selected for option in fields[0].options],
            [True, False],
        )
        self.assertEqual(fields[0].options[1].table_index, 0)
        self.assertEqual(fields[0].options[1].row_index, 0)
        self.assertEqual(fields[0].options[1].cell_index, 1)
        self.assertEqual(fields[0].options[1].control_index, 1)

    def test_normalizes_bilingual_yes_no_group_as_single_choice(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            table = document.add_table(rows=1, cols=2)
            table.cell(0, 0).text = "Ist das Verfahren dokumentiert?"
            option_paragraph = table.cell(0, 1).paragraphs[0]
            add_checkbox(option_paragraph, "Ja / yes")
            add_checkbox(option_paragraph, "Nein / no")
            document.save(input_path)

            fields = extract_docx_control_fields(input_path)

        self.assertEqual(len(fields), 1)
        self.assertEqual(fields[0].answer_type, AnswerType.SINGLE_CHOICE)
        self.assertEqual(
            [option.label for option in fields[0].options],
            ["Yes", "No"],
        )

    def test_extracts_static_yes_no_group_without_trailing_text_target(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            table = document.add_table(rows=1, cols=3)
            table.cell(0, 0).text = "Is the procedure documented?"
            table.cell(0, 1).text = "O Yes\nO No"
            document.save(input_path)

            extraction = extract_docx(input_path)

        self.assertEqual(extraction.text_fields, ())
        self.assertEqual(len(extraction.choice_fields), 1)
        field = extraction.choice_fields[0]
        self.assertEqual(field.label, "Is the procedure documented?")
        self.assertEqual(field.answer_type, AnswerType.SINGLE_CHOICE)
        self.assertEqual(
            [option.label for option in field.options],
            ["Yes", "No"],
        )
        self.assertEqual(
            {option.control_kind for option in field.options},
            {OptionControlKind.STATIC_TEXT_MARKER},
        )
        self.assertEqual(
            [option.control_index for option in field.options],
            [0, 1],
        )

    def test_extracts_vertical_blank_marker_column_as_multiple_choice(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            table = document.add_table(rows=3, cols=3)
            prompt = table.cell(0, 0).merge(table.cell(2, 0))
            prompt.text = "Which certifications do you have?"
            for row_index, label in enumerate(("ISO22000", "IFS", "BRC")):
                table.cell(row_index, 2).text = label
            document.save(input_path)

            extraction = extract_docx(input_path)

        self.assertEqual(extraction.text_fields, ())
        self.assertEqual(len(extraction.choice_fields), 1)
        field = extraction.choice_fields[0]
        self.assertEqual(field.answer_type, AnswerType.MULTIPLE_CHOICE)
        self.assertEqual(
            [option.label for option in field.options],
            ["ISO22000", "IFS", "BRC"],
        )
        self.assertEqual(
            {option.control_kind for option in field.options},
            {OptionControlKind.BLANK_CELL_MARKER},
        )
        self.assertEqual(
            [option.row_index for option in field.options],
            [0, 1, 2],
        )

    def test_marks_attachment_requests_and_company_stamps_manual_only(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            table = document.add_table(rows=2, cols=2)
            table.cell(0, 0).text = "Please attach your latest hygiene rules"
            table.cell(1, 0).text = "Company stamp:"
            document.save(input_path)

            fields = extract_docx_fields(input_path)

        self.assertEqual(
            [field.answer_type for field in fields],
            [AnswerType.MANUAL_ONLY, AnswerType.MANUAL_ONLY],
        )

    def test_splits_distinct_checkbox_paragraphs_inside_one_cell(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            table = document.add_table(rows=1, cols=2)
            table.cell(0, 0).text = "Warehouse"
            answer_cell = table.cell(0, 1)
            first_paragraph = answer_cell.paragraphs[0]
            first_paragraph.add_run("Pallet exchange: ")
            add_checkbox(first_paragraph, "Ja / yes")
            add_checkbox(first_paragraph, "Nein / no")
            second_paragraph = answer_cell.add_paragraph("Hydraulic ramp: ")
            add_checkbox(second_paragraph, "Ja / yes")
            add_checkbox(second_paragraph, "Nein / no")
            document.save(input_path)

            fields = extract_docx_control_fields(input_path)

        self.assertEqual(
            [(field.label, field.answer_type) for field in fields],
            [
                ("Pallet exchange:", AnswerType.SINGLE_CHOICE),
                ("Hydraulic ramp:", AnswerType.SINGLE_CHOICE),
            ],
        )
        self.assertEqual(
            [[option.control_index for option in field.options] for field in fields],
            [[0, 1], [2, 3]],
        )

    def test_keeps_distinct_control_cell_after_a_wide_merged_question(self) -> None:
        """A later cell must not be lost when temporary XML IDs are reused."""
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            table = document.add_table(rows=1, cols=8)
            question_cell = table.cell(0, 1).merge(table.cell(0, 6))
            question_paragraph = question_cell.paragraphs[0]
            question_paragraph.add_run("Storage (")
            add_checkbox(question_paragraph, "own and/or")
            add_checkbox(
                question_paragraph,
                "external) is included in the HACCP concept",
            )
            answer_paragraph = table.cell(0, 7).paragraphs[0]
            add_checkbox(answer_paragraph, "Yes")
            add_checkbox(answer_paragraph, "No")
            document.save(input_path)

            fields = extract_docx_control_fields(input_path)

        self.assertEqual(len(fields), 2)
        self.assertEqual(
            fields[0].label,
            "Storage (own and/or external) is included in the HACCP concept",
        )
        self.assertEqual(
            [option.label for option in fields[0].options],
            ["own and/or", "external"],
        )
        self.assertEqual(fields[1].answer_type, AnswerType.SINGLE_CHOICE)
        self.assertEqual(fields[1].label, fields[0].label)

    def test_detail_row_keeps_the_preceding_checkbox_question_as_context(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            table = document.add_table(rows=2, cols=3)
            table.cell(0, 0).text = "58"
            table.cell(0, 1).text = "Is the traceability system checked regularly?"
            add_checkbox(table.cell(0, 2).paragraphs[0], "Yes")
            add_checkbox(table.cell(0, 2).paragraphs[0], "No")
            table.cell(1, 0).text = "59"
            table.cell(1, 1).text = "Please describe the measures taken:"
            table.cell(1, 2).text = ""
            document.save(input_path)

            fields = extract_docx_fields(input_path)

        detail_field = next(
            field for field in fields if "describe the measures" in field.label
        )
        self.assertIn(
            "Previous controlled question: 58 Is the traceability system checked regularly?",
            detail_field.context_labels,
        )
    def test_extracts_text_slots_inside_a_mixed_warehouse_cell(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            table = document.add_table(rows=2, cols=2)

            table.cell(0, 0).text = "Warehouse"
            address_cell = table.cell(0, 1)
            address_cell.paragraphs[0].text = "Different warehouse address:"
            choice_paragraph = address_cell.add_paragraph()
            add_checkbox(choice_paragraph, "No")
            add_checkbox(choice_paragraph, "Yes")
            choice_paragraph.add_run(":").add_break()
            address_cell.add_paragraph("Warehouse opening hours:")
            address_cell.add_paragraph()

            table.cell(1, 0).text = "Warehouse"
            details_cell = table.cell(1, 1)
            details_cell.paragraphs[0].text = "Maximum pallet height:  "
            ramp_paragraph = details_cell.add_paragraph("Hydraulic ramp needed: ")
            add_checkbox(ramp_paragraph, "Yes")
            add_checkbox(ramp_paragraph, "No")
            document.save(input_path)

            fields = [
                field
                for field in extract_docx_field_candidates(input_path)
                if field.cell_paragraph_index is not None
            ]
            controls = extract_docx_control_fields(input_path)

        self.assertEqual(
            [field.label for field in fields],
            [
                "Different warehouse address:",
                "Warehouse opening hours:",
                "Maximum pallet height:",
            ],
        )
        self.assertEqual(
            [field.cell_paragraph_index for field in fields],
            [1, 3, 0],
        )
        self.assertEqual(
            [field.label for field in controls],
            ["Different warehouse address:", "Hydraulic ramp needed:"],
        )

    def test_splits_repeated_yes_no_pairs_using_left_paragraph_labels(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            table = document.add_table(rows=1, cols=2)
            question_cell = table.cell(0, 0)
            question_cell.text = "Rodents controlled?"
            question_cell.add_paragraph("Birds controlled?")
            option_paragraph = table.cell(0, 1).paragraphs[0]
            for label in ("Ja / yes", "Nein / no", "Ja / yes", "Nein / no"):
                add_checkbox(option_paragraph, label)
            document.save(input_path)

            fields = extract_docx_control_fields(input_path)

        self.assertEqual(
            [field.label for field in fields],
            ["Rodents controlled?", "Birds controlled?"],
        )
        self.assertEqual(
            [field.answer_type for field in fields],
            [AnswerType.SINGLE_CHOICE, AnswerType.SINGLE_CHOICE],
        )
        self.assertEqual(
            [[option.control_index for option in field.options] for field in fields],
            [[0, 1], [2, 3]],
        )

    def test_marks_underlined_single_control_as_manual_only(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            table = document.add_table(rows=1, cols=2)
            table.cell(0, 0).text = "Describe the method:"
            add_checkbox(table.cell(0, 1).paragraphs[0], "_________________")
            document.save(input_path)

            fields = extract_docx_control_fields(input_path)

        self.assertEqual(len(fields), 1)
        self.assertEqual(fields[0].answer_type, AnswerType.MANUAL_ONLY)

    def test_extracts_consecutive_checkbox_paragraphs_as_multiple_choice(
            self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            document.add_paragraph("Available certificates:")
            document.add_paragraph("")
            for label in ("BRC", "IFS", "FSSC 22000"):
                add_checkbox(document.add_paragraph(), label)
            document.save(input_path)

            fields = extract_docx_control_fields(input_path)

        self.assertEqual(len(fields), 1)
        self.assertEqual(fields[0].label, "Available certificates:")
        self.assertEqual(fields[0].answer_type, AnswerType.MULTIPLE_CHOICE)
        self.assertEqual(
            [option.label for option in fields[0].options],
            ["BRC", "IFS", "FSSC 22000"],
        )
        self.assertEqual(
            [option.paragraph_index for option in fields[0].options],
            [2, 3, 4],
        )

    def test_extracts_inline_single_checkbox_as_boolean(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            paragraph = document.add_paragraph("I accept the declaration: ")
            add_checkbox(paragraph, "Accepted", checked=True)
            document.save(input_path)

            fields = extract_docx_control_fields(input_path)

        self.assertEqual(len(fields), 1)
        self.assertEqual(fields[0].label, "I accept the declaration:")
        self.assertEqual(fields[0].answer_type, AnswerType.BOOLEAN_CHECKBOX)
        self.assertTrue(fields[0].options[0].current_selected)

    def test_extracts_table_text_and_coordinates(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            table = document.add_table(rows=2, cols=2)
            table.cell(0, 0).text = "Company Name"
            table.cell(0, 1).text = ""
            table.cell(1, 0).text = "Address"
            table.cell(1, 1).text = "Existing value"
            document.save(input_path)

            cells = extract_table_cells(input_path)

        self.assertEqual(
            [cell.model_dump() for cell in cells],
            [
                {
                    "table_index": 0,
                    "row_index": 0,
                    "cell_index": 0,
                    "text": "Company Name",
                },
                {
                    "table_index": 0,
                    "row_index": 0,
                    "cell_index": 1,
                    "text": "",
                },
                {
                    "table_index": 0,
                    "row_index": 1,
                    "cell_index": 0,
                    "text": "Address",
                },
                {
                    "table_index": 0,
                    "row_index": 1,
                    "cell_index": 1,
                    "text": "Existing value",
                },
            ],
        )

    def test_merged_cell_aliases_do_not_repeat_labels_or_targets(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            table = document.add_table(rows=1, cols=4)
            label_cell = table.cell(0, 0).merge(table.cell(0, 1))
            label_cell.text = "Company name"
            answer_cell = table.cell(0, 2).merge(table.cell(0, 3))
            answer_cell.text = ""
            document.save(input_path)

            cells = extract_table_cells(input_path)
            fields = extract_docx_fields(input_path)

        self.assertEqual([cell.cell_index for cell in cells], [0, 2])
        self.assertEqual(len(fields), 1)
        self.assertEqual(fields[0].label, "Company name")
        self.assertEqual(fields[0].cell_index, 2)

    def test_formats_structure_for_inspection(self) -> None:
        cells = [
            DocumentCell(
                table_index=0,
                row_index=0,
                cell_index=0,
                text="Company Name",
            ),
            DocumentCell(
                table_index=0,
                row_index=0,
                cell_index=1,
                text="",
            ),
        ]

        self.assertEqual(
            format_table_structure(cells),
            "TABLE 0\nROW 0\nCELL 0: Company Name\nCELL 1: ",
        )

    def test_rejects_non_docx_files(self) -> None:
        with self.assertRaisesRegex(ValueError, "Expected a .docx file"):
            extract_table_cells("questionnaire.pdf")

    def test_reports_missing_docx_files(self) -> None:
        with self.assertRaisesRegex(FileNotFoundError, "DOCX file not found"):
            extract_table_cells("missing-questionnaire.docx")

    def test_reports_invalid_docx_files(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            input_path.write_text("not a Word document", encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "Could not open DOCX file"):
                extract_table_cells(input_path)

    def test_document_field_rejects_negative_coordinates(self) -> None:
        with self.assertRaises(ValidationError):
            DocumentField(
                field_index=0,
                label="Company Name",
                table_index=-1,
                row_index=0,
                cell_index=1,
            )


if __name__ == "__main__":
    unittest.main()
