"""Materialize only observed, supported response targets; no semantic matching."""

import re

from ingestion.docx.text_spans import choice_label
from models.interpretation import FieldInterpretation, NativeTargetKind
from models.questionnaire import AnswerType, DocumentOption, OptionControlKind, TextSpan


CHOICE_TYPES = {AnswerType.SINGLE_CHOICE, AnswerType.MULTIPLE_CHOICE, AnswerType.BOOLEAN_CHECKBOX}
CONTROL_KINDS = {
    NativeTargetKind.NATIVE_CHECKBOX: OptionControlKind.NATIVE_CHECKBOX,
    NativeTargetKind.LEGACY_CHECKBOX: OptionControlKind.LEGACY_FORM_CHECKBOX,
    NativeTargetKind.STATIC_MARKER: OptionControlKind.STATIC_TEXT_MARKER,
    NativeTargetKind.PARENTHESIZED_MARKER: OptionControlKind.PARENTHESIZED_MARKER,
    NativeTargetKind.BLANK_TEXT: OptionControlKind.BLANK_CELL_MARKER,
    NativeTargetKind.CONTENT_CONTROL_ITEM: OptionControlKind.CONTENT_CONTROL_ITEM,
}


def normalize_text_locations(mapping, inventory):
    """Give each separately mapped blank cell its own fixed answer request.

    No question or value is inferred. The model must explicitly map all these
    separate cells to the same request. Unknown/mixed/overlapping locations and
    different rows retain their original proposal for normal validation.
    """
    if mapping.answer_type not in {AnswerType.TEXT, AnswerType.MULTILINE_TEXT, AnswerType.DATE, AnswerType.NUMBER}:
        return (mapping,)
    targets = {target.target_id: target for target in inventory.targets}
    if any(identifier not in targets for identifier in mapping.target_ids):
        return (mapping,)
    selected = [targets[identifier] for identifier in mapping.target_ids]
    if len(selected) < 2 or any(target.kind != NativeTargetKind.BLANK_TEXT for target in selected):
        return (mapping,)
    positions = [dict(target.coordinates) for target in selected]
    if (any("table_index" not in position or "cell_paragraph_index" in position for position in positions)
            or len({(position["table_index"], position["row_index"]) for position in positions}) != 1
            or len({target.source_id for target in selected}) != len(selected)):
        return (mapping,)
    return tuple(FieldInterpretation.model_validate({**mapping.model_dump(), "target_ids": (target.target_id,)})
                 for target in selected)


def align_header_sources(mapping, inventory):
    """Use the mapped column's own header when a reply cites the whole header row.

    Only references the model already selected can be retained. This does not
    name a responsibility, interpret a label or choose an answer value.
    """
    if len(mapping.target_ids) != 1 or mapping.answer_type not in {
            AnswerType.TEXT, AnswerType.MULTILINE_TEXT, AnswerType.DATE, AnswerType.NUMBER}:
        return mapping
    sources = {source.source_id: source for source in inventory.sources}
    targets = {target.target_id: target for target in inventory.targets}
    if mapping.target_ids[0] not in targets or any(identifier not in sources for identifier in mapping.question_source_ids):
        return mapping
    location = dict(targets[mapping.target_ids[0]].coordinates)
    if "table_index" not in location:
        return mapping
    selected = [sources[identifier] for identifier in mapping.question_source_ids]
    positions = [dict(source.coordinates) for source in selected]
    if (any(position.get("table_index") != location["table_index"]
            or position.get("row_index", location["row_index"]) >= location["row_index"] for position in positions)
            or len({position["row_index"] for position in positions}) != 1):
        return mapping
    aligned = tuple(source.source_id for source, position in zip(selected, positions)
                    if position["cell_index"] <= location["cell_index"] < position["cell_index"] + source.column_span)
    return mapping.model_copy(update={"question_source_ids": aligned}) if aligned else mapping


CHOICE_TYPES = {AnswerType.SINGLE_CHOICE, AnswerType.MULTIPLE_CHOICE, AnswerType.BOOLEAN_CHECKBOX}


def add_native_column_heading(mapping, inventory, offered_source_ids):
    """Cite the heading of the table column that holds a box group, if the reply omitted it.

    A row can hold several Yes/No groups, one per column ("in the product",
    "in the same facility", "on the same line"). The model chooses the question,
    the group and the fact; this only adds the column's own heading as context,
    so the groups stay distinguishable and the verifier sees the full request.
    The heading is the nearest non-empty cell above in the same column that
    holds no boxes. A group over several columns needs one heading spanning them all.
    """
    if mapping.answer_type not in CHOICE_TYPES:
        return mapping
    targets = {target.target_id: target for target in inventory.targets}
    if any(identifier not in targets for identifier in mapping.target_ids):
        return mapping
    cells = {_cell_position(targets[identifier]) for identifier in mapping.target_ids}
    # One row of one table; the group's columns must share one heading cell
    # (a "Present in product?" heading spanning its "Yes" and "No" columns).
    if None in cells or len({cell[:3] for cell in cells}) != 1:
        return mapping
    headings = [_column_heading(cell, inventory) for cell in cells]
    if None in headings or len({heading.source_id for heading in headings}) != 1:
        return mapping
    heading = headings[0]
    cited = set(mapping.question_source_ids) | set(mapping.context_source_ids)
    candidates = [identifier for identifier in (heading.source_id, f"{heading.source_id}.p0")
                  if identifier in offered_source_ids]
    if not candidates or cited & {heading.source_id, f"{heading.source_id}.p0"}:
        return mapping
    if len(mapping.context_source_ids) >= 12:
        return mapping
    return mapping.model_copy(update={"context_source_ids": (*mapping.context_source_ids, candidates[0])})


BOX_GLYPHS = "☐☒☑□■ \t\r\n"


def add_native_option_labels(mapping, inventory, offered_source_ids):
    """Cite the caption the layout shows for a box that has none, if the reply omitted it.

    Two layouts only: a single box in a line of text ("GMP ☐") is captioned by
    that line, and a box alone in an otherwise empty table cell is captioned by
    its column heading ("Contained", "Not added"). The model still chooses the
    question, the group and which box to tick; a citation it gave always wins.
    """
    if mapping.answer_type not in CHOICE_TYPES:
        return mapping
    targets = {target.target_id: target for target in inventory.targets}
    sources = {source.source_id: source for source in inventory.sources}
    labels = dict(mapping.option_label_source_ids)
    for identifier in mapping.target_ids:
        target = targets.get(identifier)
        if target is None or target.label or identifier in labels or target.kind not in CONTROL_KINDS:
            continue
        caption = _box_caption(target, inventory, sources)
        if caption is not None and caption.source_id in offered_source_ids:
            labels[identifier] = caption.source_id
    if labels == dict(mapping.option_label_source_ids):
        return mapping
    return mapping.model_copy(update={"option_label_source_ids": labels})


def _box_caption(target, inventory, sources):
    source = sources.get(target.source_id)
    if source is None:
        return None
    boxes_here = sum(1 for item in inventory.targets
                     if item.source_id == target.source_id and item.kind in CONTROL_KINDS)
    # A Google Sheets checkbox cell reads "TRUE"/"FALSE": that is the box, not a caption.
    if source.text.strip(BOX_GLYPHS) and source.text.strip().casefold() not in {"true", "false"}:
        # A line of text with one box: the line is the box's caption.
        return source if boxes_here == 1 and not is_response_label(source.text) else None
    cell = _cell_position(target)
    return _caption_above(cell, inventory) if cell is not None else None


def _caption_above(cell, inventory):
    """The nearest text above a box in its own column ("Ja", "Nein", "Contained").

    Unlike a context heading, a Yes/No caption counts here: it names this box.
    Text spanning several columns that hold boxes in this row (a section title
    over "Ja" and "Nein") names no single box, so the box stays unnamed.
    """
    kind, container, row, column = cell
    container_key, column_key = ("sheet_index", "column_index") if kind == "sheet" else ("table_index", "cell_index")
    boxed = {_cell_position(target) for target in inventory.targets if target.kind in CONTROL_KINDS}
    box_columns = {position[3] for position in boxed if position is not None and position[:3] == cell[:3]}
    best = None
    for source in inventory.sources:
        location = dict(source.coordinates)
        if (source.hidden or source.has_formula or not source.text.strip() or "cell_paragraph_index" in location
                or location.get(container_key) != container or location.get("row_index", row) >= row
                or not location[column_key] <= column < location[column_key] + source.column_span
                or (kind, container, location["row_index"], location[column_key]) in boxed):
            continue
        if best is None or location["row_index"] > dict(best.coordinates)["row_index"]:
            best = source
    if best is None:
        return None
    first = dict(best.coordinates)[column_key]
    covered = set(range(first, first + best.column_span))
    return None if len(covered & box_columns) > 1 else best


def _cell_position(target):
    """(table or sheet, row, column) of a target in a table cell, else None."""
    position = dict(target.coordinates)
    if "sheet_index" in position:
        return ("sheet", position["sheet_index"], position["row_index"], position["column_index"])
    if "table_index" in position and "cell_index" in position:
        return ("table", position["table_index"], position["row_index"], position["cell_index"])
    return None


def _column_heading(cell, inventory):
    kind, container, row, column = cell
    container_key, column_key = ("sheet_index", "column_index") if kind == "sheet" else ("table_index", "cell_index")
    boxed = {_cell_position(target) for target in inventory.targets if target.kind in CONTROL_KINDS}
    best = None
    for source in inventory.sources:
        location = dict(source.coordinates)
        if (source.hidden or source.has_formula or not source.text.strip() or "cell_paragraph_index" in location
                or location.get(container_key) != container or location.get("row_index", row) >= row
                or not location[column_key] <= column < location[column_key] + source.column_span
                or (kind, container, location["row_index"], location[column_key]) in boxed
                or is_response_label(source.text)):
            continue
        if best is None or location["row_index"] > dict(best.coordinates)["row_index"]:
            best = source
    # A heading spanning the whole table (a section title) does not name one column.
    if best is not None and best.column_span > 1 and dict(best.coordinates)[column_key] == 0:
        return None
    return best


def is_response_label(text):
    """Recognize pure choice/confirmation captions, never their full question.

    These words and marker characters describe controls. Removing them must
    leave nothing; a sentence that also contains them remains question text.
    """
    if choice_label(text) is not None:
        return True
    remaining = re.sub(
        r"\b(?:not\s+applicable|nicht\s+(?:zutreffend|anwendbar)|yes|no|ja|nein|n/?a|confirm|bestätigen)\b",
        "", text, flags=re.IGNORECASE,
    )
    return bool(text.strip()) and not remaining.strip(" \t\r\n()[]/:,;.-☐☒☑□○◯OoXx✓✔")


def native_option_column(target, inventory):
    """Observe a bare control's literal column caption, without grouping it.

    Only non-control cells containing an exact Yes/No/N/A caption qualify.
    The model must still cite that source and identify the complete question.
    """
    if target.label or target.kind not in CONTROL_KINDS:
        return None
    position = dict(target.coordinates)
    if 'sheet_index' in position:
        return _sheet_option_column(target, position, inventory)
    if 'table_index' not in position:
        return None
    occupied = {(dict(item.coordinates).get('table_index'), dict(item.coordinates).get('row_index'),
                 dict(item.coordinates).get('cell_index')) for item in inventory.targets
                if item.control_index is not None}
    captions = []
    for source in inventory.sources:
        location = dict(source.coordinates)
        if (source.hidden or source.has_formula or 'cell_paragraph_index' in location
                or location.get('table_index') != position['table_index']
                or location['row_index'] >= position['row_index']
                or not location['cell_index'] <= position['cell_index'] < location['cell_index'] + source.column_span
                or (location['table_index'], location['row_index'], location['cell_index']) in occupied):
            continue
        if choice_label(source.text) is not None:
            captions.append(source)
    return max(captions, key=lambda source:dict(source.coordinates)['row_index']) if captions else None


def _sheet_option_column(target, position, inventory):
    """The nearest Yes/No/N/A caption above an Excel checkbox in its own column."""
    captions = []
    for source in inventory.sources:
        location = dict(source.coordinates)
        if (source.hidden or source.has_formula or location.get('sheet_index') != position['sheet_index']
                or location['row_index'] >= position['row_index']
                or not location['column_index'] <= position['column_index'] < location['column_index'] + source.column_span):
            continue
        if choice_label(source.text) is not None:
            captions.append(source)
    return max(captions, key=lambda source: dict(source.coordinates)['row_index']) if captions else None


def _header_group_complete(proposal, sources, targets):
    """A row under Yes/No/N/A headings must include its whole physical group."""
    references = [sources[identifier] for identifier in proposal.option_label_source_ids.values()]
    selected = [targets[identifier] for identifier in proposal.target_ids]
    for reference in references:
        location = dict(reference.coordinates)
        if "table_index" not in location:
            continue
        headers = sorted((dict(source.coordinates)["cell_index"], choice_label(source.text))
                         for source in sources.values() if "cell_paragraph_index" not in dict(source.coordinates)
                         and dict(source.coordinates).get("table_index") == location["table_index"]
                         and dict(source.coordinates).get("row_index") == location["row_index"]
                         and choice_label(source.text))
        groups = []
        group = []
        for column, label in headers:
            if label in {item[1] for item in group}:
                groups.append(group)
                group = []
            group.append((column, label))
        groups.append(group)
        for group in groups:
            if location["cell_index"] not in {column for column, _ in group} or not {"Yes", "No"} <= {label for _, label in group}:
                continue
            rows = {dict(target.coordinates).get("row_index") for target in selected}
            for row in rows:
                present = {dict(target.coordinates).get("cell_index") for target in selected
                           if dict(target.coordinates).get("row_index") == row
                           and dict(target.coordinates).get("table_index") == location["table_index"]}
                if not {column for column, _ in group} <= present:
                    return False
    return True


def adjacent_answer_area_finding(target, sources, targets):
    """Observe a possible answer area; adjacency alone cannot assign its owner."""
    position = dict(target.coordinates)
    if 'table_index' not in position:
        return None
    container = sources[target.source_id]
    if 'cell_paragraph_index' in position:
        container = sources.get(container.parent_id, container)
    next_column = position['cell_index'] + container.column_span
    for source in sources.values():
        other = dict(source.coordinates)
        if ('cell_paragraph_index' in other or other.get('table_index') != position['table_index']
                or other.get('row_index') != position['row_index'] or other.get('cell_index') != next_column):
            continue
        adjacent = [item for item in targets.values() if item.source_id == source.source_id
                    or sources[item.source_id].parent_id == source.source_id]
        own_label = any(item.kind == NativeTargetKind.LABEL_END for item in adjacent)
        choice = any(item.kind in CONTROL_KINDS and item.kind != NativeTargetKind.BLANK_TEXT for item in adjacent)
        response_caption = re.fullmatch(r'\s*(?:answer|response|antwort)\s*:\s*', source.text, re.IGNORECASE)
        if own_label and not choice and not response_caption:
            continue  # A parallel labelled field is not this label's answer box.
        if response_caption or not source.text.strip() or any(
                item.kind not in {NativeTargetKind.LABEL_END, NativeTargetKind.INSPECTION} for item in adjacent):
            if any(item.writable and item.kind != NativeTargetKind.INSPECTION for item in adjacent):
                return "adjacent_answer_area_observed", "advisory"
            return "adjacent_unsupported_area_observed", "review"
    return None


def _cell_source(source, sources):
    return sources.get(source.parent_id, source) if 'cell_paragraph_index' in dict(source.coordinates) else source


def response_grid_label_finding(target, sources, targets, *, include_headers=True):
    """Require review for label edits in an observed repeated response grid.

    Three explicit label/response pairs establish the grid. Mere adjacency or
    generated Excel positions do not. This never chooses a replacement target.
    """
    container = _cell_source(sources[target.source_id], sources)
    position = dict(container.coordinates)
    scope, column = ('table_index', 'cell_index') if 'table_index' in position else ('sheet_index', 'column_index')
    if scope not in position or container.row_span != 1:
        return None
    cells = {(dict(source.coordinates).get('row_index'), dict(source.coordinates).get(column)): source
             for source in sources.values() if 'cell_paragraph_index' not in dict(source.coordinates)
             and dict(source.coordinates).get(scope) == position[scope]}
    areas, labelled, choices = set(), set(), set()
    for candidate in targets.values():
        source = sources[candidate.source_id]
        containers = {source.source_id, source.parent_id}
        if candidate.kind == NativeTargetKind.LABEL_END:
            labelled.update(containers)
        if candidate.kind in CONTROL_KINDS and candidate.kind != NativeTargetKind.BLANK_TEXT:
            choices.update(containers)
        if (not candidate.writable or not candidate.present_in_file
                or candidate.kind in {NativeTargetKind.INSPECTION, NativeTargetKind.LABEL_END}):
            continue
        areas.update(containers)
    rows = set()
    for (row, index), source in cells.items():
        if (index != position[column] or source.row_span != 1 or source.hidden or source.has_formula
                or not source.text.strip() or is_response_label(source.text)):
            continue
        response = cells.get((row, index + source.column_span))
        if response is not None and response.source_id in areas:
            caption = re.fullmatch(r'\s*(?:answer|response|antwort)\s*:\s*', response.text, re.IGNORECASE)
            if response.source_id in labelled and response.source_id not in choices and not caption:
                continue  # A parallel labelled field owns its own blank.
            rows.add(row)
    if len(rows) >= 3 and position['row_index'] in rows:
        return 'label_inside_response_grid', 'review'
    if not include_headers:
        return None
    # A matrix header is followed by repeated explicit blank rows in at least
    # two columns. Those cells are headers, even when their text ends in a colon.
    header_row = position['row_index']
    response_columns = 0
    for (row, index), source in cells.items():
        if row != header_row or source.hidden or source.has_formula or not source.text.strip():
            continue
        below = [cells.get((row + offset, index)) for offset in (1, 2, 3)]
        if all(cell is not None and not cell.text.strip() and cell.source_id in areas for cell in below):
            response_columns += 1
    if response_columns >= 2:
        return 'label_inside_response_grid', 'review'
    return None


def response_grid_mapping_finding(proposal, sources, targets):
    """A repeated explicit response row cannot silently write outside its grid.

    This checks only the model's association. It never chooses another answer
    area, groups options or constrains distant labels without this native proof.
    """
    questions = {_cell_source(sources[identifier], sources).source_id for identifier in proposal.question_source_ids}
    for candidate in targets.values():
        if candidate.kind != NativeTargetKind.LABEL_END:
            continue
        label = _cell_source(sources[candidate.source_id], sources)
        if label.source_id not in questions or not response_grid_label_finding(
                candidate, sources, targets, include_headers=False):
            continue
        position = dict(label.coordinates)
        scope = 'table_index' if 'table_index' in position else 'sheet_index'
        for identifier in proposal.target_ids:
            target = dict(targets[identifier].coordinates)
            if target.get(scope) != position[scope] or target.get('row_index') != position['row_index']:
                return 'response_grid_target_mismatch', 'review'
    return None


def choice_review_findings(proposal, sources, targets):
    """Possible omitted options require review, not deletion of the AI mapping."""
    selected = [targets[identifier] for identifier in proposal.target_ids]
    selected_ids = set(proposal.target_ids)
    for other in targets.values():
        if not other.current_selected or other.target_id in selected_ids:
            continue
        position = dict(other.coordinates)
        for target in selected:
            own = dict(target.coordinates)
            same_cell = (own.get('table_index') is not None
                         and all(own.get(key) == position.get(key) for key in ('table_index', 'row_index', 'cell_index')))
            same_paragraph = (own.get('paragraph_index') is not None
                              and position.get('paragraph_index') == own['paragraph_index'])
            adjacent_options = (own.get('paragraph_index') is not None
                and position.get('paragraph_index') is not None
                and abs(position['paragraph_index'] - own['paragraph_index']) == 1
                and is_response_label(sources[other.source_id].text)
                and is_response_label(sources[target.source_id].text))
            if same_cell or same_paragraph or adjacent_options:
                yield "nearby_existing_choice_unmapped"
                break
    if not _header_group_complete(proposal, sources, targets):
        yield "header_choice_group_needs_review"


def materialize_response(proposal, sources, targets, format_name):
    selected = [targets[identifier] for identifier in proposal.target_ids]
    if proposal.answer_type == AnswerType.MANUAL_ONLY:
        if len(selected) != 1 or proposal.choice_selections or proposal.option_label_source_ids:
            return None, "unsupported_target_kind"
        # A visible signature/stamp/bank blank remains an accounted-for request.
        # Manual-only is never writable, regardless of the physical blank kind.
        return {**dict(selected[0].coordinates), "answer_type": AnswerType.MANUAL_ONLY}, None
    if len(selected) == 1 and selected[0].kind == NativeTargetKind.INSPECTION:
        if selected[0].writable:
            return None, "unsupported_target_kind"
        if proposal.choice_selections or proposal.option_label_source_ids:
            return None, "choice_metadata_on_text_field"
        return {**dict(selected[0].coordinates), "answer_type": AnswerType.MANUAL_ONLY}, None
    if any(not target.writable for target in selected):
        return None, "unsupported_control_display"
    if (format_name == "XLSX" and len(selected) == 1
            and selected[0].kind == NativeTargetKind.BLANK_TEXT
            and proposal.answer_type in {AnswerType.BOOLEAN_CHECKBOX, AnswerType.SINGLE_CHOICE}
            and not proposal.choice_selections and not proposal.option_label_source_ids
            and not sources[selected[0].source_id].text.strip()):
        return {**dict(selected[0].coordinates), "answer_type": AnswerType.TEXT}, None
    if proposal.answer_type not in CHOICE_TYPES:
        if proposal.choice_selections or proposal.option_label_source_ids:
            return None, "choice_metadata_on_text_field"
        if len(selected) != 1:
            return None, "unsupported_target_kind"
        target = selected[0]
        source = sources[target.source_id]
        if target.current_selected:
            return None, "target_is_not_blank"
        if target.kind not in {NativeTargetKind.BLANK_TEXT, NativeTargetKind.TEXT_PLACEHOLDER,
                               NativeTargetKind.LABEL_END, NativeTargetKind.LEGACY_TEXT_FIELD,
                               NativeTargetKind.CONTENT_CONTROL}:
            return None, "unsupported_target_kind"
        if target.kind == NativeTargetKind.BLANK_TEXT and source.text.strip():
            return None, "target_is_not_blank"
        location = dict(target.coordinates)
        if target.kind == NativeTargetKind.CONTENT_CONTROL:
            if format_name != "DOCX" or target.control_index is None or target.text_span is None:
                return None, "unsupported_target_kind"
            # The writer replaces the control's own text; the read-back checks this range.
            start, end, expected = target.text_span
            location["content_control_index"] = target.control_index
            location["text_span"] = TextSpan(start=start, end=end, expected=expected)
            location["answer_type"] = AnswerType.TEXT
            return location, None
        if target.kind == NativeTargetKind.LEGACY_TEXT_FIELD:
            if format_name != "DOCX" or target.control_index is None:
                return None, "unsupported_target_kind"
            location["form_field_index"] = target.control_index
            location["answer_type"] = AnswerType.TEXT   # one line: Word input boxes hold no breaks
            return location, None
        if target.kind == NativeTargetKind.LABEL_END and format_name == "XLSX":
            if not source.text.endswith(":") or target.label is None or target.label.strip() != source.text:
                return None, "invalid_text_anchor"
            location["write_prefix"] = target.label.rstrip() + " "
        if target.kind in {NativeTargetKind.TEXT_PLACEHOLDER, NativeTargetKind.LABEL_END} and format_name == "DOCX":
            if target.text_span is None:
                return None, "unsupported_target_kind"
            start, end, expected = target.text_span
            label_end = (target.kind == NativeTargetKind.LABEL_END and 0 < start == end <= len(source.text)
                         and source.text[:start].endswith(":") and expected == ""
                         and (start == len(source.text) or source.text[start].isspace()))
            if not label_end and (not 0 <= start < end <= len(source.text)
                                  or source.text[start:end] != expected or not expected):
                return None, "invalid_text_anchor"
            location["text_span"] = TextSpan(start=start, end=end, expected=expected)
            location["answer_type"] = (AnswerType.TEXT if proposal.answer_type == AnswerType.MULTILINE_TEXT
                                       else proposal.answer_type)
        return location, None
    # Excel offers one choice control: its in-cell checkbox. Other Excel choices stay manual.
    excel_checkboxes = format_name == "XLSX" and all(
        target.kind == NativeTargetKind.NATIVE_CHECKBOX for target in selected)
    if format_name != "DOCX" and not excel_checkboxes:
        return None, "unsupported_response_type"
    if not set(proposal.option_label_source_ids) <= set(proposal.target_ids):
        return None, "option_label_target_not_offered"
    options = []
    for target in selected:
        kind = CONTROL_KINDS.get(target.kind)
        if kind is None:
            return None, "unsupported_target_kind"
        label = target.label
        reference = proposal.option_label_source_ids.get(target.target_id)
        if reference is not None:
            observed = sources[reference].text.strip()
            if label and (choice_label(label) or label) != (choice_label(observed) or observed):
                return None, "conflicting_option_label_reference"
            label = observed
        if not label:
            return None, "missing_option_label_reference"
        location = dict(target.coordinates)
        if target.kind == NativeTargetKind.BLANK_TEXT and (
                reference is None or sources[target.source_id].text.strip()
                or "table_index" not in location or "cell_paragraph_index" in location):
            return None, "unsupported_target_kind"
        if target.kind != NativeTargetKind.BLANK_TEXT and target.control_index is None:
            return None, "invalid_control_index"
        span = None
        if target.text_span is not None:
            start, end, expected = target.text_span
            if not 0 <= start <= end <= len(sources[target.source_id].text):
                return None, "invalid_text_anchor"
            if sources[target.source_id].text[start:end] != expected:
                return None, "invalid_text_anchor"
            span = TextSpan(start=start, end=end, expected=expected)
        options.append(DocumentOption(label=choice_label(label) or label,
                                      current_selected=target.current_selected,
                                      control_kind=kind, control_index=target.control_index or 0,
                                      text_span=span, **location))
    labels = [option.label.casefold() for option in options]
    if len(set(labels)) != len(labels):
        return None, "duplicate_choice_label"
    binary = set(labels) in ({"yes", "no"}, {"yes", "no", "n/a"})
    answer_type = AnswerType.SINGLE_CHOICE if binary else proposal.answer_type
    if answer_type == AnswerType.BOOLEAN_CHECKBOX and len(options) >= 2:
        # A row of captioned boxes ("wird umgesetzt" / "wird nicht umgesetzt") is one
        # choice among them, even when the reply calls it a checkbox. A box is then
        # ticked only by a yes/no fact for a negated pair, or by a checked selection.
        answer_type = AnswerType.SINGLE_CHOICE
    if answer_type == AnswerType.SINGLE_CHOICE and len(options) == 1 and choice_label(options[0].label) is None:
        # One captioned box mapped on its own ("für oben genanntes Unternehmen") confirms
        # its caption; it is ticked only by a Yes fact. A lone Yes or No box of a pair
        # stays incomplete, so the correction step maps the whole pair.
        answer_type = AnswerType.BOOLEAN_CHECKBOX
    if answer_type == AnswerType.SINGLE_CHOICE and len(options) < 2:
        return None, "incomplete_choice_group"
    if answer_type == AnswerType.BOOLEAN_CHECKBOX and (
            len(options) != 1 or choice_label(options[0].label) not in {None, "Yes"}):
        return None, "incomplete_choice_group"
    kinds = {option.control_kind for option in options}
    anchored = [option.text_span is not None for option in options]
    native = {OptionControlKind.NATIVE_CHECKBOX, OptionControlKind.LEGACY_FORM_CHECKBOX}
    if not (all(anchored) or kinds <= native or kinds == {OptionControlKind.BLANK_CELL_MARKER}):
        return None, "unsupported_mixed_controls"
    selection_ids = [selection.target_id for selection in proposal.choice_selections]
    if len(set(selection_ids)) != len(selection_ids) or not set(selection_ids) <= set(proposal.target_ids):
        return None, "invalid_choice_selection"
    if any(not set(selection.knowledge_ids) <= set(proposal.knowledge_ids)
           for selection in proposal.choice_selections):
        return None, "choice_knowledge_not_offered"
    return {"answer_type": answer_type, "options": options}, None


def targets_overlap(first, second):
    """Whole blanks overlap their contents; separate anchored slots do not."""
    left, right = dict(first.coordinates), dict(second.coordinates)
    if first.target_id == second.target_id:
        return True
    if "sheet_index" in left or "sheet_index" in right:
        return left == right
    if left.get("paragraph_index") != right.get("paragraph_index"):
        return False
    if any(left.get(key) != right.get(key) for key in ("table_index", "row_index", "cell_index")):
        return False
    if ("cell_paragraph_index" in left and "cell_paragraph_index" in right
            and left["cell_paragraph_index"] != right["cell_paragraph_index"]):
        return False
    # Native control indexes address the whole cell for writing, but their
    # observed label source identifies the actual paragraph. A different blank
    # paragraph cannot overwrite that control. A whole-cell blank still can.
    first_paragraph = (first.source_id if "cell_paragraph_index" in left else
                       first.label_source_id if first.label_source_id != first.source_id else None)
    second_paragraph = (second.source_id if "cell_paragraph_index" in right else
                        second.label_source_id if second.label_source_id != second.source_id else None)
    if first_paragraph is not None and second_paragraph is not None and first_paragraph != second_paragraph:
        return False
    if first.kind == NativeTargetKind.BLANK_TEXT or second.kind == NativeTargetKind.BLANK_TEXT:
        return True
    if NativeTargetKind.LEGACY_TEXT_FIELD in {first.kind, second.kind}:
        # Separate input boxes in one paragraph are separate answer areas.
        return (first.kind == second.kind and first.source_id == second.source_id
                and first.control_index == second.control_index)
    if first.text_span is not None and second.text_span is not None and left == right:
        a, b, _ = first.text_span
        c, d, _ = second.text_span
        return max(a, c) < min(b, d) or a == c
    return False
