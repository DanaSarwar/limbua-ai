"""Prepare contextual document sections for the authorized company model.

Visible document text, including existing answers and selected options, is
permitted model input. Physical structure and original-input checks remain;
the former employee question-text whitelist has been removed.
"""

from dataclasses import dataclass, field
from hashlib import sha256
import json
from types import SimpleNamespace

from openpyxl.utils.cell import get_column_letter

from models.interpretation import DocumentInventory, NativeTargetKind
from models.questionnaire import AnswerType
from questionnaire.answer_checks import native_contact_column
from questionnaire.assistant_knowledge import AssistantKnowledge
from questionnaire.model_references import ModelReferences
from questionnaire.response_targets import is_response_label, native_option_column, response_grid_label_finding


MAX_DOCUMENT_CHARS = 750000


@dataclass(frozen=True)
class DiscoveryIssue:
    reason: str
    reference_ids: tuple[str, ...] = ()
    stage: str = "discovery"


@dataclass(frozen=True)
class DiscoveryDocument:
    document: dict = field(repr=False)
    source_ids: frozenset[str]
    target_ids: frozenset[str]
    references: ModelReferences = field(repr=False)
    issues: tuple[DiscoveryIssue, ...] = ()


def check_inventory_input(inventory: DocumentInventory) -> None:
    if sha256(inventory.source_path.read_bytes()).hexdigest() != inventory.input_sha256:
        raise ValueError("Input changed after inventory; prepare it again.")


def _project_sources(sources):
    """Show identical whole-cell/paragraph text once, with exact source aliases.

    The full native inventory remains unchanged. Equal text in different cells
    is not interchangeable, and differing paragraphs keep their own text.
    """
    sources = list({source.source_id: source for source in sources}.values())
    whole_cells = {source.source_id: source for source in sources
                   if "table_index" in dict(source.coordinates)
                   and "cell_paragraph_index" not in dict(source.coordinates)}
    aliases = {}
    for source in sources:
        parent = whole_cells.get(source.parent_id)
        if (parent is not None and source.text == parent.text
                and source.has_formula == parent.has_formula):
            aliases.setdefault(parent.source_id, []).append(source.source_id)
    aliased = {identifier for items in aliases.values() for identifier in items}
    return [{
        "source_id": source.source_id,
        "source_aliases": aliases.get(source.source_id, []),
        "parent_id": source.parent_id,
        "text": source.text,
        "role": "response_label" if is_response_label(source.text) else "document_text",
        "coordinates": dict(source.coordinates),
        "column_span": source.column_span,
        "row_span": source.row_span,
        "has_formula": source.has_formula,
        "text_span": source.text_span,
    } for source in sources if source.text.strip() and source.source_id not in aliased]


def _source_ids(regions):
    return frozenset(identifier for region in regions for source in region["sources"]
                     for identifier in (source["source_id"], *source["source_aliases"]))


def _project_regions(inventory: DocumentInventory):
    check_inventory_input(inventory)
    sources = {source.source_id: source for source in inventory.sources}
    targets = {target.target_id: target for target in inventory.targets}
    if len(sources) != len(inventory.sources) or len(targets) != len(inventory.targets):
        raise ValueError("Native inventory IDs must be unique.")
    if any(target.source_id not in sources for target in inventory.targets):
        raise ValueError("Native target source is missing.")
    projected = []
    seen_regions = set()
    offered_targets = set()
    for region in inventory.regions:
        if region.region_id in seen_regions:
            raise ValueError("Native inventory region IDs must be unique.")
        seen_regions.add(region.region_id)
        if (any(identifier not in sources for identifier in region.source_ids)
                or any(identifier not in targets for identifier in region.target_ids)):
            raise ValueError("Native inventory region reference is missing.")
        visible_sources = [sources[identifier] for identifier in region.source_ids
                           if not sources[identifier].hidden]
        local_targets = []
        for identifier in region.target_ids:
            target = targets[identifier]
            if sources[target.source_id].hidden or identifier in offered_targets:
                continue
            local_targets.append(target)
            offered_targets.add(identifier)
        if not any(source.text.strip() for source in visible_sources) and not local_targets:
            continue
        projected_sources = _project_sources(visible_sources)
        projected.append({
            "region_id": region.region_id,
            "sources": projected_sources,
            "targets": [{
                "target_id": target.target_id,
                "source_id": target.source_id,
                "coordinates": dict(target.coordinates),
                "nearby_text_ids": [source["source_id"] for source in projected_sources],
                "kind": target.kind.value,
                "current_selected": target.current_selected,
                "label": target.label,
                "writable": target.writable,
                "present_in_file": target.present_in_file,
                "text_span": target.text_span,
                "label_source_id": target.label_source_id,
                **({"placement_review": "label_inside_response_grid"}
                   if target.kind.value == "label_end" and response_grid_label_finding(target, sources, targets)
                   else {}),
            } for target in local_targets],
        })
    covered = _source_ids(projected)
    if covered != {source.source_id for source in inventory.sources if not source.hidden and source.text.strip()}:
        raise ValueError("Visible document content is absent from native regions.")
    return projected


def mapping_document_view(document):
    """Transmit visible text, a row layout and a mechanical location index.

    v0.9.9 replaced the raw Word/Excel XML with ``layout``: for each row or
    paragraph, which text sources (S) and answer slots (T) it contains. The XML
    was about 70% of the document tokens and repeated what the page pictures
    and positions already show. The model still identifies the questions.
    """
    coordinate_formats = []

    def position(coordinates):
        # Repeat the property names once per native coordinate shape. The first
        # array value selects that shape; every following value stays exact.
        names = list(coordinates)
        if names not in coordinate_formats:
            coordinate_formats.append(names)
        return [coordinate_formats.index(names), *coordinates.values()]

    return {
        "format": document["format"],
        "text_sources": {source["source_id"]: source["text"]
                         for region in document["regions"] for source in region["sources"]},
        "coordinate_formats": coordinate_formats,
        "source_positions": {source["source_id"]: position(source["coordinates"])
                             for region in document["regions"] for source in region["sources"]},
        "layout": [{"r": region["region_id"],
                    "s": [source["source_id"] for source in region["sources"]],
                    **({"t": [target["target_id"] for target in region["targets"]]} if region["targets"] else {})}
                   for region in document["regions"]],
        "index_contract": (
            "text_sources is an exact ID-to-visible-text lookup, not a question list. "
            "source_positions and location coordinates use [format_index, ...values]. "
            "coordinate_formats[format_index] names those values in order. "
            "The values are exact original zero-based positions; "
            "copy IDs exactly rather than deriving them from coordinates. write_effect "
            "describes the native edit: appending inside a label is not filling its next cell. "
            "layout lists, in document order, each row or paragraph (r) with its "
            "text sources (s) and answer locations (t). A Word cell and its paragraphs can "
            "both appear; the paragraph IDs are the precise text containers. Choose questions "
            "and group options yourself. Inspection anchors are read-only. Missing XLSX cells "
            "in the index are observed empty positions, not missing question text. "
            "merged_ranges lists Excel merged cells (for example A2:C2): one answer area. "
            "Page pictures show layout. Never return answer values."
            " A blank's native_contact_column is its observed header source/type, "
            "not a model guess or a company fact. Cite that header for this target; "
            "do not substitute another column's header or change the required detail."
            " native_option_column is an observed Yes/No/N/A column caption, not "
            "a question or option group. For an unlabeled box cite its source_id "
            "in option_label_source_ids; retain its footnote and full instructions."
            " fill_content_control is a Word input box: its visible text is a placeholder (for example"
            " 'Click or tap here to enter text.'), not an answer or a question. choose_list_item is one item"
            " of a dropdown; its label is the exact item text."
            " Pictures show appearance; originals stay local."
        ),
        "locations": [{
            "target_id": target["target_id"], "source_id": target["source_id"],
            "kind": target["kind"],
            "coordinates": position(target["coordinates"]),
            "write_effect": ({"blank_text": "fill_empty_area", "text_placeholder": "replace_blank_span",
                              "legacy_text_field": "fill_input_box",
                              "content_control": "fill_content_control",
                              "content_control_item": "choose_list_item",
                              "label_end": "append_inside_existing_label", "inspection": "read_only"}
                             .get(target["kind"], "mark_option")),
            **({"label": target["label"]} if target.get("label") else {}),
            **({"text_span": target["text_span"]} if target.get("text_span") else {}),
            **({"label_source_id": target["label_source_id"]} if target.get("label_source_id") else {}),
            **({"selected": True} if target.get("current_selected") else {}),
            **({"writable": False} if not target.get("writable", True) else {}),
            **({"present_in_file": False} if not target.get("present_in_file", True) else {}),
            **({"placement_review": target["placement_review"]} if target.get("placement_review") else {}),
            **({"native_contact_column": document['native_contact_columns'][target['target_id']]}
               if target['target_id'] in document.get('native_contact_columns', {}) else {}),
            **({"native_option_column": document['native_option_columns'][target['target_id']]}
               if target['target_id'] in document.get('native_option_columns', {}) else {}),
        } for region in document["regions"] for target in region["targets"]],
        "limitations": document["limitations"],
        **({"merged_ranges": document["merged_ranges"]} if document.get("merged_ranges") else {}),
    }


def prepare_discovery_document(
        inventory: DocumentInventory, *, knowledge: AssistantKnowledge,
        max_content_chars: int = MAX_DOCUMENT_CHARS, max_targets: int = 2000,
) -> DiscoveryDocument:
    """Build one complete native view; oversized inputs are never split."""
    if (type(max_content_chars) is not int or not 256 <= max_content_chars <= 800000
            or type(max_targets) is not int or not 1 <= max_targets <= 2000):
        raise ValueError("Invalid discovery payload limits.")
    regions = _project_regions(inventory)
    source_ids = _source_ids(regions)
    target_ids = frozenset(target["target_id"] for region in regions for target in region["targets"])
    references = ModelReferences.for_document(inventory, knowledge)
    document = references.document({"format": inventory.format_name, "context_regions": [], "regions": regions})
    # Read-only type/citation constraints beside real blank-cell addresses.
    # The model still identifies questions, responsibilities and answer groups.
    for target in inventory.targets:
        caption = native_option_column(target, inventory)
        if caption is not None and target.target_id in target_ids:
            document.setdefault('native_option_columns', {})[references.targets[target.target_id]] = {
                'source_id': references.sources[caption.source_id], 'text': caption.text}
        if target.kind != NativeTargetKind.BLANK_TEXT or target.target_id not in target_ids:
            continue
        origin = SimpleNamespace(target_ids=(target.target_id,))
        source, kind = native_contact_column(origin, inventory, answer_type=AnswerType.TEXT)
        if source is not None:
            document.setdefault('native_contact_columns', {})[references.targets[target.target_id]] = {
                'source_id': references.sources[source.source_id], 'text': source.text, 'kind': kind}
    document["limitations"] = inventory.limitations
    if inventory.format_name == "XLSX":
        document["merged_ranges"] = _merged_ranges(inventory)
    size = len(json.dumps(mapping_document_view(document), ensure_ascii=False, separators=(",", ":")))
    issues = ()
    if size > max_content_chars or len(target_ids) > max_targets:
        issues = (DiscoveryIssue(reason="single_request_document_exceeds_limit"),)
    return DiscoveryDocument(document=document, source_ids=source_ids, target_ids=target_ids,
                             references=references, issues=issues)


def _merged_ranges(inventory: DocumentInventory) -> list[str]:
    """Excel merged cells as A1-style ranges, e.g. ``A2:C2``, in sheet order.

    A merged range is one answer area even when it spans several columns.
    The old XML view carried this; the compact view lists it explicitly.
    """
    ranges = []
    for source in inventory.sources:
        if source.column_span <= 1 and source.row_span <= 1:
            continue
        position = dict(source.coordinates)
        row, column = position["row_index"] + 1, position["column_index"] + 1
        start = f"{get_column_letter(column)}{row}"
        end = f"{get_column_letter(column + source.column_span - 1)}{row + source.row_span - 1}"
        ranges.append(f"{start}:{end}")
    return ranges
