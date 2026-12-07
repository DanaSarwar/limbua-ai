"""Command-line arguments and presentation; processing lives in the service."""

import argparse
import asyncio
from datetime import date
from pathlib import Path

from questionnaire.inspection import DocumentInspection, inspect_document
from questionnaire.model_client import model_api_key
from knowledge.base import load_knowledge_base
from models.answers import QuestionnaireError
from models.knowledge import RoleReference
from models.processing import ProcessingRequest, ProcessingResult
from models.questionnaire import DocumentOption
from questionnaire.service import field_location as _field_location, run_assisted_questionnaire


def _option_location(option: DocumentOption) -> str:
    """Return one readable location for a selectable document control."""
    if option.paragraph_index is not None:
        return (
            f"DOCX paragraph {option.paragraph_index}, "
            f"control {option.control_index}"
        )
    if option.table_index is not None:
        return (
            "DOCX table cell "
            f"(table={option.table_index}, row={option.row_index}, "
            f"cell={option.cell_index}, control={option.control_index})"
        )
    if option.sheet_index is not None:
        return (
            "XLSX cell "
            f"(sheet={option.sheet_index}, row={option.row_index}, "
            f"column={option.column_index})"
        )
    return "unknown control"


def print_inspection(
        input_path: Path,
        inspection: DocumentInspection,
) -> None:
    """Print a read-only structure and normalized-field report."""
    print("Limbua AI inspection mode (read-only)")
    print(f"Input: {input_path}")
    print(f"Format: {inspection.format_name}")
    print("Structure:")
    for line in inspection.structure_lines:
        print(f"- {line}")

    if inspection.parser_error is None:
        print("Parser status: supported layout")
    else:
        print("Parser status: unsupported layout")
        print(f"Parser reason: {inspection.parser_error}")

    print(f"Detected candidate fields: {len(inspection.candidate_fields)}")
    print(f"Structurally safe text fields: {len(inspection.fields)}")
    if inspection.fields:
        print("Target coordinates below are zero-based.")

    for field in inspection.fields:
        label = " | ".join(
            part.strip()
            for part in field.label.splitlines()
            if part.strip()
        )
        has_value = (
                field.current_value is not None
                and bool(field.current_value.strip())
        )
        value_status = "present (will be preserved)" if has_value else "blank"
        print(f"- [{field.field_index}] {label}")
        print(f"  Target: {_field_location(field)}")
        if field.context_labels:
            print(f"  Context: {' > '.join(field.context_labels)}")
        print(f"  Answer type: {field.answer_type.value}")
        print(f"  Applicability: {field.applicability.value}")
        if field.applicability_reason:
            print(f"  Condition: {field.applicability_reason}")
        print(f"  Current value: {value_status}")

    print(f"Detected supported choice groups: {len(inspection.choice_fields)}")
    for field in inspection.choice_fields:
        print(f"- [{field.field_index}] {field.label}")
        if field.context_labels:
            print(f"  Context: {' > '.join(field.context_labels)}")
        print(f"  Answer type: {field.answer_type.value}")
        print(f"  Applicability: {field.applicability.value}")
        if field.applicability_reason:
            print(f"  Condition: {field.applicability_reason}")
        for option in field.options:
            selection = "selected" if option.current_selected else "not selected"
            print(f"  Option: {option.label} ({selection})")
            print(f"    Target: {_option_location(option)}")


def print_processing_result(result: ProcessingResult, verbose: bool = False) -> None:
    """Display service outcomes without reconstructing matching decisions."""
    eligible = [item for item in result.fields if item.eligible_for_matching]
    skipped = [item for item in result.fields if not item.eligible_for_matching]
    print("Assisted draft: review the document before sending it to a customer.")
    for issue in result.diagnostics:
        print(f"- {issue.stage}: {issue.reason}" + (f" (field {issue.field_index})" if issue.field_index is not None else ""))
    if verbose:
        print("Limbua AI started!")
        if result.profile_id:
            print(f"Knowledge profile: {result.profile_id}")
        if result.signer_id:
            print(f"Selected signer: {result.signer_id}")
        print(f"Resolved {result.knowledge_count} safe knowledge intents.")
        if skipped:
            print(f"Safety gate left {len(skipped)} conditional or unsupported fields blank:")
            for item in skipped:
                print(f"- [{item.field_index}] {item.label} ({item.detail or item.answer_type.value})")
        if eligible:
            print(f"Found {len(eligible)} candidate fields:")
            for item in eligible:
                print(f"- [{item.field_index}] {item.label}")
                if item.context_labels:
                    print(f"  Context: {' > '.join(item.context_labels)}")
            print("\nLocally validated answer proposals:")
            for item in eligible:
                print(f"- {item.label}")
                if item.context_labels:
                    print(f"  Context: {' > '.join(item.context_labels)}")
                print(f"  Knowledge intent: {item.knowledge_id or 'MANUAL_REVIEW'}")
                print(f"  Confidence: {item.confidence}\n")
    print(f"Completed {result.format_name}: filled {result.filled_count} of "
          f"{len(result.fields)} detected fields.")
    print(f"Saved: {result.output_path}")


def _role_overrides_from_args(args: argparse.Namespace) -> dict[str, RoleReference]:
    """Convert explicit CLI selectors into typed context role references."""
    definitions = {
        "respondent": ("entity", args.respondent),
        "manufacturer": ("entity", args.manufacturer),
        "production_site": ("site", args.production_site),
        "product": ("product", args.product),
        "customer": ("customer", args.customer),
        "market": ("market", args.market),
        "signer": ("person", args.signer),
    }
    return {
        role: RoleReference(kind=kind, id=identifier)
        for role, (kind, identifier) in definitions.items()
        if identifier is not None
    }


def _parse_as_of(value: str | None) -> date | None:
    """Parse an optional ISO date used for certificate and review gates."""
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise ValueError("--as-of must use YYYY-MM-DD format.") from error


def _parse_completion_date(value: str | None) -> date | None:
    """Parse an optional questionnaire completion date."""
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise ValueError(
            "--completion-date must use YYYY-MM-DD format."
        ) from error


def _build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Limbua AI supplier questionnaire assistant"
    )
    parser.add_argument("--input", help="Path to a DOCX or XLSX questionnaire")
    parser.add_argument("--output", help="Path for the filled questionnaire")
    parser.add_argument(
        "--profile",
        default=None,
        help="Knowledge context profile ID (default: the default profile Knowledge names)",
    )
    parser.add_argument("--product", help="Override the product catalog ID")
    parser.add_argument("--customer", help="Override the customer catalog ID")
    parser.add_argument(
        "--production-site",
        help="Override the production-site catalog ID",
    )
    parser.add_argument("--respondent", help="Override the respondent entity ID")
    parser.add_argument(
        "--manufacturer",
        help="Override the manufacturer entity ID",
    )
    parser.add_argument("--market", help="Override the market catalog ID")
    parser.add_argument(
        "--signer",
        help="Select the employee ID used for the completion/signature block",
    )
    parser.add_argument("--language", help="Answer language, for example en or de")
    parser.add_argument(
        "--as-of",
        help="Validity date in YYYY-MM-DD format (default: today)",
    )
    parser.add_argument(
        "--completion-date",
        help="Completion date in YYYY-MM-DD format (default: today)",
    )
    parser.add_argument(
        "--list-profiles",
        action="store_true",
        help="List available context profiles and exit",
    )
    parser.add_argument(
        "--list-signers",
        action="store_true",
        help="List active employees available for --signer and exit",
    )
    parser.add_argument(
        "--inspect",
        action="store_true",
        help="Inspect document structure and detected fields without filling",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Show extracted fields, matching decisions, and safety details",
    )
    return parser


def main() -> None:
    """Parse CLI arguments, resolve context, dispatch, and report safe errors."""
    parser = _build_argument_parser()
    args = parser.parse_args()

    try:
        if args.inspect:
            if args.list_profiles or args.list_signers:
                raise ValueError(
                    "--inspect cannot be combined with a list command."
                )
            if not args.input:
                raise ValueError("--input is required with --inspect.")
            if args.output:
                raise ValueError("--output cannot be used with --inspect.")

            input_path = Path(args.input)
            print_inspection(input_path, inspect_document(input_path))
            return

        if args.list_profiles and args.list_signers:
            raise ValueError(
                "--list-profiles and --list-signers cannot be combined."
            )
        if args.list_profiles:
            knowledge_base = load_knowledge_base()
            for profile_id, profile in knowledge_base.profiles.items():
                print(f"{profile_id}: {profile.label}")
            return
        if args.list_signers:
            knowledge_base = load_knowledge_base()
            for person_id, person in knowledge_base.catalog.people.items():
                if person.active:
                    print(f"{person_id}: {person.name}")
            return

        if not args.input or not args.output:
            raise ValueError(
                "--input and --output are required unless listing profiles "
                "or signers, or inspecting a document."
            )

        input_path = Path(args.input)
        output_path = Path(args.output)
        request = ProcessingRequest(
            input_path=input_path, output_path=output_path,
            profile_id=args.profile, role_overrides=_role_overrides_from_args(args),
            language=args.language, as_of=_parse_as_of(args.as_of),
            completion_date=_parse_completion_date(args.completion_date),
        )
        result = asyncio.run(run_assisted_questionnaire(request, api_key=model_api_key()))
        print_processing_result(result, verbose=args.verbose)
    except (QuestionnaireError, ValueError, OSError) as error:
        # A failed save can leave a partial file; never claim none was created.
        print(f"Error: {error} Processing did not complete.")
        raise SystemExit(1)


if __name__ == "__main__":
    from questionnaire.local_settings import load_local_settings
    load_local_settings()          # .env: model server and optional data root
    main()
