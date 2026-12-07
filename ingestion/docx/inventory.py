"""Inventory Word body containers and controls without question heuristics.

This reads structure only. Visible text, including existing answers, may enter
the developer-authorized model context; writing still protects existing answers.
"""

import re
from dataclasses import replace
from pathlib import Path

from docx.oxml.ns import qn

from ingestion.docx.controls import _checkbox_selected, _legacy_checkbox_selected, _split_checkbox_content
from ingestion.docx.content_controls import (
    control_type, list_items, paragraph_controls, showing_placeholder,
)
from ingestion.docx.form_fields import form_text_fields, text_offset_before
from ingestion.docx.text_spans import (
    boxes_follow_captions, choice_label, parenthesized_choices, span_is_writable, square_choices,
)
from ingestion.docx.package import open_docx_document
from ingestion.docx.structure import _top_level_blocks, _visible_xml_text
from models.interpretation import (
    DocumentInventory, NativeRegion, NativeSource, NativeTarget, NativeTargetKind,
)


CHOICE_WORDS = r"(?:yes|no|ja|nein|n/?a|not\s+applicable|nicht\s+(?:zutreffend|anwendbar))"
PARENTHESIZED_MARKER = re.compile(
    rf"\b(?P<label>{CHOICE_WORDS})\s*\(\s*(?P<mark>[xX✓✔]?)\s*\)", re.IGNORECASE,
)
STATIC_MARKER = re.compile(
    rf"(?<!\w)(?P<mark>[Oo○◯☐□Xx☒☑])\s*(?P<label>{CHOICE_WORDS})\b", re.IGNORECASE,
)
TEXT_PLACEHOLDER = re.compile(r"[_.…·]{3,}")
SELECTED_MARKERS = frozenset("Xx☒☑✓✔")
NON_TEXT_TARGET_TAGS = {
    qn(f"w:{tag}") for tag in (
        "sdt", "drawing", "pict", "object", "fldChar", "fldSimple", "tbl", "txbxContent",
        "instrText", "hyperlink", "footnoteReference", "endnoteReference",
    )
}
OMITTED_CONTENT_TAGS = frozenset(qn(f"w:{tag}") for tag in (
    "tbl", "drawing", "pict", "object", "txbxContent",
))


def _text(element) -> str:
    return _visible_xml_text(element, excluded_tags=OMITTED_CONTENT_TAGS)


def _hidden(element) -> bool:
    return any(
        node.tag in {qn("w:vanish"), qn("w:webHidden")}
        and node.get(qn("w:val"), "1").casefold() not in {"0", "false", "off"}
        for node in element.iter()
    )


def _plain_blank(element) -> bool:
    return not _text(element) and not _hidden(element) and not any(
        node.tag in NON_TEXT_TARGET_TAGS for node in element.iter()
    )


def _segments(element, text):
    """Keep tab/break-separated text spans, without interpreting their labels."""
    raw = []
    def visit(node):
        if node.tag in OMITTED_CONTENT_TAGS:
            return
        if node.tag in {qn('w:tab'), qn('w:br'), qn('w:cr')}:
            raw.append('\t')
        elif node.tag == qn('w:t'):
            raw.append(node.text or '')
        for child in node:
            visit(child)
    visit(element)
    pieces = [' '.join(piece.split()) for piece in ''.join(raw).split('\t')]
    result, cursor = [], 0
    for piece in pieces:
        if piece:
            start = text.find(piece, cursor)
            if start < 0:
                return ()
            result.append((start, start + len(piece), piece))
            cursor = start + len(piece)
    return tuple(result) if len(result) > 1 else ()


def _form_text_targets(element, source_id, coordinates) -> list[NativeTarget]:
    """Old Word FORMTEXT input boxes in one paragraph.

    ``text_span`` marks where the box sits in the paragraph's visible text, so
    the read-back can check that the answer landed exactly there.
    """
    targets = []
    for index, field in enumerate(form_text_fields(element)):
        offset = text_offset_before(element, field)
        targets.append(NativeTarget(
            f"{source_id}.legacy_text_field.{index}", source_id, NativeTargetKind.LEGACY_TEXT_FIELD,
            coordinates, control_index=index, current_selected=not field.is_blank,
            writable=field.writable, text_span=(offset, offset, ""),
        ))
    return targets


def _content_control_targets(paragraph, source_id, coordinates, document) -> list[NativeTarget]:
    """Word content controls in one paragraph: a text box, or one option per list item.

    Each target carries the control's exact text range in the paragraph, so the
    read-back can check that only the control changed. A control showing its
    placeholder is empty. A control whose text runs over several paragraphs is
    not offered (it would change more than one paragraph).
    """
    from ingestion.docx.text_spans import visible_text_map
    text, positions = visible_text_map(paragraph)
    if text != _text(paragraph):
        return []
    targets = []
    for number, (sdt, holders) in enumerate(paragraph_controls(paragraph, document)):
        if sum(1 for holder in holders if holder.tag == qn("w:p") and _text(holder)) > 1:
            continue
        inside = [index for index, position in enumerate(positions) if position is not None
                  and any(holder is position[0] or holder in position[0].iterancestors() for holder in holders)]
        if not inside:
            continue
        start, end = inside[0], inside[-1] + 1
        current = text[start:end]
        empty = showing_placeholder(sdt) or not current.strip()
        if control_type(sdt) == "text":
            targets.append(NativeTarget(
                f"{source_id}.content_control.{number}", source_id, NativeTargetKind.CONTENT_CONTROL,
                coordinates, control_index=number, current_selected=not empty, text_span=(start, end, current),
            ))
            continue
        for item_number, item in enumerate(list_items(sdt)):
            if showing_placeholder(sdt) and item.strip() == current.strip():
                continue    # the empty first entry ("Choose an item.") is the placeholder, not an answer
            targets.append(NativeTarget(
                f"{source_id}.content_control.{number}.item.{item_number}", source_id,
                NativeTargetKind.CONTENT_CONTROL_ITEM, coordinates, control_index=number * 1000 + item_number,
                current_selected=not empty and current.strip() == item.strip(), label=item,
                text_span=(start, end, current),
            ))
    return targets


# Kinds that may share a paragraph with checkboxes: an inline detail line such
# as "[ ] Other: ______" or "[ ] Other: [input box]".
INLINE_DETAIL_KINDS = frozenset({NativeTargetKind.TEXT_PLACEHOLDER, NativeTargetKind.LEGACY_TEXT_FIELD})


def _paragraph_locations(element, source_id, coordinates):
    """Index physical blanks and separated labels; never bind a question."""
    text = _text(element)
    segments = _segments(element, text)
    sources = [NativeSource(f'{source_id}.seg{index}', source_id, value, coordinates,
                            hidden=_hidden(element), text_span=(start, end))
               for index, (start, end, value) in enumerate(segments)]
    form_fields = _form_text_targets(element, source_id, coordinates)
    targets = _text_markers(text, source_id, coordinates, element, segments=segments)
    if form_fields:
        # The input box is the answer area; a colon before it is not a second one.
        targets = [target for target in targets if target.kind != NativeTargetKind.LABEL_END] + form_fields
    if segments:
        targets = [target for target in targets if target.kind != NativeTargetKind.LABEL_END]
        for index, (_, end, value) in enumerate(segments):
            if value.endswith(':') and span_is_writable(element, end, end, ''):
                targets.append(NativeTarget(
                    f'{source_id}.seg{index}.label_end', source_id, NativeTargetKind.LABEL_END,
                    coordinates, label=value, text_span=(end, end, ''),
                    label_source_id=f'{source_id}.seg{index}',
                ))
    if text and not targets and not _controls(element, source_id, coordinates):
        # Every ordinary text container can be reported as a real, unsupported
        # question. This anchor permits inspection only, never appending a value
        # to existing text that happens to look like an unfinished answer.
        targets.append(NativeTarget(f'{source_id}.inspect', source_id,
                                    NativeTargetKind.INSPECTION, coordinates, writable=False))
    if _hidden(element):
        targets = []
    return sources, targets


def _caption_before_single_box(prompt, labels):
    """Read "Yes ☐" (caption first) like "☐ Yes".

    The splitter assumes a caption follows its box, so a lone box after an exact
    Yes/No/N/A word got no name. Only one box with nothing after it qualifies;
    every other paragraph keeps its labels unchanged.
    """
    if len(labels) != 1:
        return labels
    label, selected = labels[0]
    caption = choice_label(prompt.strip())
    if caption is None or not re.fullmatch(r"(?:Option \d+)?", label):
        return labels
    return [(caption, selected)]


BOX_GLYPHS = "☐☒☑□■ \t\n"


def _caption_in_own_cell(element, paragraphs, source_id, label_by_control, source_by_control):
    """A cell with one box and one exact Yes/No/N/A word names that box.

    Word often stores the caption as its own paragraph and the checkbox as a
    separate content-control block ("Yes" then "☐"). That box is not inside the
    caption's paragraph, so the paragraph splitter cannot name it. Any other
    text in the cell, or a second box, leaves the box unnamed as before.
    """
    controls = [node for node in element.iter() if node.tag in {qn("w14:checkbox"), qn("w:checkBox")}]
    if len(controls) != 1:
        return
    existing = label_by_control.get(controls[0], "")
    if existing and not re.fullmatch(r"Option \d+", existing):
        return  # The box already has its own caption.
    caption = choice_label(_text(element).strip(BOX_GLYPHS))
    owners = [index for index, paragraph in enumerate(paragraphs) if _text(paragraph).strip(BOX_GLYPHS)]
    if caption is None or len(owners) != 1 or paragraphs[owners[0]] is element:
        return
    label_by_control[controls[0]] = caption
    source_by_control[controls[0]] = f"{source_id}.p{owners[0]}"


def _controls(element, source_id, coordinates) -> list[NativeTarget]:
    """Describe physical controls, without grouping or interpreting them."""
    targets = []
    # Option text ends at its actual paragraph boundary. Reading a whole cell
    # as one inline sequence attached the next instruction/question to "No".
    # Control indexes still belong to the original container used by the writer.
    paragraphs = list(element.findall(qn("w:p"))) or [element]
    label_by_control, source_by_control = {}, {}
    for paragraph_index, paragraph in enumerate(paragraphs):
        prompt, labels = _split_checkbox_content(paragraph)
        ordered = [node for node in paragraph.iter() if node.tag in {qn("w14:checkbox"), qn("w:checkBox")}]
        labels = _caption_before_single_box(prompt, labels)
        if len(ordered) == len(labels):
            label_by_control.update((control, label) for control, (label, _) in zip(ordered, labels))
            source_by_control.update((control, f"{source_id}.p{paragraph_index}" if paragraph is not element else source_id)
                                     for control in ordered)
    _caption_in_own_cell(element, paragraphs, source_id, label_by_control, source_by_control)
    for tag, kind, selected in (
        (qn("w14:checkbox"), NativeTargetKind.NATIVE_CHECKBOX, _checkbox_selected),
        (qn("w:checkBox"), NativeTargetKind.LEGACY_CHECKBOX, _legacy_checkbox_selected),
    ):
        for index, control in enumerate(element.iter(tag)):
            ancestors = []
            for parent in control.iterancestors():
                if parent is element:
                    break
                ancestors.append(parent)
            if any(parent.tag in OMITTED_CONTENT_TAGS for parent in ancestors):
                continue
            display_available = True
            if kind == NativeTargetKind.NATIVE_CHECKBOX:
                content_control = next((parent for parent in control.iterancestors() if parent.tag == qn("w:sdt")), None)
                content = content_control.find(qn("w:sdtContent")) if content_control is not None else None
                display_available = content is not None and next(content.iter(qn("w:t")), None) is not None
            targets.append(NativeTarget(
                f"{source_id}.{kind.value}.{index}", source_id, kind, coordinates,
                control_index=index, current_selected=selected(control),
                label=(label_by_control.get(control) if not re.fullmatch(
                    r"Option \d+", label_by_control.get(control, "")) else None),
                writable=display_available,
                label_source_id=source_by_control.get(control),
            ))
    return targets


def _text_markers(text, source_id, coordinates, element, *, segments=()) -> list[NativeTarget]:
    targets = []
    # Preserve the established binary labels, including footnote suffixes and
    # letter/circle markers. Square glyphs additionally support arbitrary labels.
    markers = {match.span("mark"): choice_label(match.group("label"))
               for match in STATIC_MARKER.finditer(text)}
    for offset, _, segment in segments or ((0, len(text), text),):
        # "Yes ☐ No ☐": the pattern above pairs each box with the word AFTER it,
        # which is the next option's caption. Then the caption before the box wins.
        captions_first = boxes_follow_captions(segment) is not None
        for label, start, end, _ in square_choices(segment):
            if captions_first:
                markers[(offset + start, offset + end)] = label
            else:
                markers.setdefault((offset + start, offset + end), label)
    if text.strip() in {"X", "x", "O", "o", "○", "◯"}:
        markers.setdefault((0, 1), None)
    for index, ((start, end), label) in enumerate(sorted(markers.items())):
        expected = text[start:end]
        if span_is_writable(element, start, end, expected):
            targets.append(NativeTarget(
                f"{source_id}.static_marker.{index}", source_id, NativeTargetKind.STATIC_MARKER,
                coordinates, control_index=index, current_selected=expected in SELECTED_MARKERS,
                label=label, text_span=(start, end, expected),
            ))
    for index, match in enumerate(TEXT_PLACEHOLDER.finditer(text)):
        start, end = match.span()
        expected = text[start:end]
        if span_is_writable(element, start, end, expected):
            targets.append(NativeTarget(
                f"{source_id}.text_placeholder.{index}", source_id, NativeTargetKind.TEXT_PLACEHOLDER,
                coordinates, control_index=index, text_span=(start, end, expected),
            ))
    for index, (label, start, end, expected) in enumerate(parenthesized_choices(text)):
        if span_is_writable(element, start, end, expected):
            targets.append(NativeTarget(
                f"{source_id}.parenthesized_marker.{index}", source_id, NativeTargetKind.PARENTHESIZED_MARKER,
                coordinates, control_index=index, current_selected=expected in SELECTED_MARKERS,
                label=label, text_span=(start, end, expected),
            ))
    if text.endswith(":") and span_is_writable(element, len(text), len(text), ""):
        targets.append(NativeTarget(f"{source_id}.label_end", source_id, NativeTargetKind.LABEL_END,
                                    coordinates, text_span=(len(text), len(text), "")))
    return targets


def inventory_docx(path: Path, digest: str) -> DocumentInventory:
    document = open_docx_document(path)
    sources = []
    targets = []
    regions = []
    limitations = []
    physical_cells: dict[object, tuple[tuple[str, ...], tuple[str, ...]]] = {}
    for kind, index, element in _top_level_blocks(document):
        if kind == "paragraph":
            source_id = f"p{index}"
            coordinates = (("paragraph_index", index),)
            text = _text(element)
            sources.append(NativeSource(source_id, "body", text, coordinates, hidden=_hidden(element)))
            local_targets = _controls(element, source_id, coordinates)
            content_controls = _content_control_targets(element, source_id, coordinates, document)
            if content_controls:
                # The controls are the answer areas; their placeholder is not question text.
                local_targets.extend(content_controls)
            elif _plain_blank(element):
                local_targets.append(NativeTarget(
                    f"{source_id}.text", source_id, NativeTargetKind.BLANK_TEXT, coordinates,
                ))
            else:
                extra_sources, markers = _paragraph_locations(element, source_id, coordinates)
                sources.extend(extra_sources)
                if local_targets:
                    markers = [target for target in markers if target.kind in INLINE_DETAIL_KINDS]
                local_targets.extend(markers)
            targets.extend(local_targets)
            regions.append(NativeRegion(source_id, tuple(source.source_id for source in sources
                                                        if source.source_id == source_id or source.parent_id == source_id), tuple(
                target.target_id for target in local_targets
            )))
            continue

        for row_index, row in enumerate(document.tables[index].rows):
            region_sources = []
            region_targets = []
            for cell_index, cell in enumerate(row.cells):
                previous = physical_cells.get(cell._tc)
                if previous is not None:
                    # Horizontal/vertical merges reference one physical cell.
                    region_sources.extend(previous[0])
                    region_targets.extend(previous[1])
                    continue
                source_id = f"t{index}.r{row_index}.c{cell_index}"
                coordinates = (
                    ("table_index", index), ("row_index", row_index), ("cell_index", cell_index),
                )
                text = _text(cell._tc)
                sources.append(NativeSource(
                    source_id, f"t{index}.r{row_index}", text, coordinates,
                    column_span=cell._tc.grid_span,
                    hidden=_hidden(cell._tc),
                ))
                local_sources = [source_id]
                local_targets = []
                if cell._tc.find(qn("w:tbl")) is not None:
                    limitations.append(f"Nested table in {source_id} is not inventoried.")
                else:
                    local_targets.extend(_controls(cell._tc, source_id, coordinates))
                    if _plain_blank(cell._tc):
                        local_targets.append(NativeTarget(
                            f"{source_id}.text", source_id, NativeTargetKind.BLANK_TEXT, coordinates,
                        ))
                    else:
                        for paragraph_index, paragraph in enumerate(cell.paragraphs):
                            paragraph_id = f"{source_id}.p{paragraph_index}"
                            paragraph_coordinates = coordinates + (
                                ("cell_paragraph_index", paragraph_index),
                            )
                            paragraph_text = _text(paragraph._p)
                            sources.append(NativeSource(
                                paragraph_id, source_id, paragraph_text, paragraph_coordinates,
                                hidden=_hidden(paragraph._p),
                            ))
                            local_sources.append(paragraph_id)
                            content_controls = _content_control_targets(
                                paragraph._p, paragraph_id, paragraph_coordinates, document)
                            if content_controls:
                                local_targets.extend(content_controls)
                            elif _plain_blank(paragraph._p):
                                local_targets.append(NativeTarget(
                                    f"{paragraph_id}.text", paragraph_id,
                                    NativeTargetKind.BLANK_TEXT, paragraph_coordinates,
                                ))
                            else:
                                extra_sources, markers = _paragraph_locations(paragraph._p, paragraph_id, paragraph_coordinates)
                                sources.extend(extra_sources)
                                local_sources.extend(source.source_id for source in extra_sources)
                                if _controls(paragraph._p, paragraph_id, paragraph_coordinates):
                                    # A checkbox can introduce an ordinary inline
                                    # detail underline. Its own protected display
                                    # must not hide the separate writable span.
                                    markers = [target for target in markers if target.kind in INLINE_DETAIL_KINDS]
                                local_targets.extend(markers)
                    # Blank paragraphs between options in a pure choice cell
                    # are layout spacing. They cannot safely hold a contractor
                    # name or a prose answer. Explicit detail spans stay usable.
                    controls = [target for target in local_targets if target.kind in {
                        NativeTargetKind.NATIVE_CHECKBOX, NativeTargetKind.LEGACY_CHECKBOX,
                        NativeTargetKind.STATIC_MARKER, NativeTargetKind.PARENTHESIZED_MARKER}]
                    labels = {target.label for target in controls if target.label}
                    if controls and all(
                            not paragraph.text.strip() or any(target.source_id == f'{source_id}.p{pi}'
                            or target.label_source_id == f'{source_id}.p{pi}' for target in controls)
                            for pi, paragraph in enumerate(cell.paragraphs)) and labels:
                        local_targets = [replace(target, writable=False) if target.kind == NativeTargetKind.BLANK_TEXT
                                         else target for target in local_targets]
                targets.extend(local_targets)
                local_target_ids = tuple(target.target_id for target in local_targets)
                physical_cells[cell._tc] = (tuple(local_sources), local_target_ids)
                region_sources.extend(local_sources)
                region_targets.extend(local_target_ids)
            regions.append(NativeRegion(
                f"t{index}.r{row_index}", tuple(dict.fromkeys(region_sources)),
                tuple(dict.fromkeys(region_targets)),
            ))

    if next(document.element.body.iter(qn("w:txbxContent")), None) is not None:
        limitations.append("Word text boxes are not inventoried.")
    if (next(document.element.body.iter(qn("w:drawing")), None) is not None
            or next(document.element.body.iter(qn("w:pict")), None) is not None):
        limitations.append("Drawing/image content is not interpreted.")
    if any(child.tag not in {qn("w:p"), qn("w:tbl"), qn("w:sectPr")}
           for child in document.element.body):
        limitations.append("Other Word body containers are not inventoried.")
    if any(control_type(properties.getparent()) is None and properties.find(qn("w14:checkbox")) is None
           for properties in document.element.body.iter(qn("w:sdtPr"))):
        # Text, date and list controls and checkboxes are supported; pictures and the like are not.
        limitations.append("Other Word content controls are not writable targets.")
    if (next(document.element.body.iter(qn("w:fldSimple")), None) is not None
            or any(node.get(qn("w:fldCharType")) == "begin" and node.find(f".//{qn('w:checkBox')}") is None
                   and node.find(f".//{qn('w:textInput')}") is None
                   for node in document.element.body.iter(qn("w:fldChar")))):
        limitations.append("Other Word field results are read-only text.")
    if any(not target.writable and target.kind in {NativeTargetKind.NATIVE_CHECKBOX,
                                                  NativeTargetKind.LEGACY_CHECKBOX} for target in targets):
        limitations.append("Some checkbox displays require manual editing.")
    limitations.append("Headers and footers are outside the body inventory.")
    return DocumentInventory(
        path, digest, "DOCX", tuple(sources), tuple(sorted(targets,
            key=lambda target: target.kind == NativeTargetKind.INSPECTION)), tuple(regions),
        tuple(dict.fromkeys(limitations)),
    )
