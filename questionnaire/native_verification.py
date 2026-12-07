"""Read back exact planned native writes; no question matching or inference."""
import re

from ingestion.docx.text_spans import choice_label
from models.interpretation import NativeTargetKind
from questionnaire.response_targets import CONTROL_KINDS

MARKED_CONTROLS = set(CONTROL_KINDS) - {NativeTargetKind.BLANK_TEXT}


def _text(value):
    # A label-end writer inserts a separator after its colon. The value itself
    # is also checked independently, so this cannot conceal damaged value text.
    return re.sub(r'\s*:\s*', ':', ' '.join(value.split()))


def _container(coordinates):
    position = dict(coordinates)
    if 'table_index' in position:
        return ('table', position['table_index'], position['row_index'], position['cell_index'])
    if 'sheet_index' in position:
        return ('sheet', position['sheet_index'], position['row_index'], position['column_index'])
    return ('paragraph', position['paragraph_index'])


def _unmarked(text):
    text = re.sub(r'(?<!\w)[OX](?=\s+(?:Yes|No|Ja|Nein)\b)', '', text)
    text = re.sub(r'\(\s*(?:[Xx✓✔]\s*)?\)', '()', text)
    return _text(text.translate(str.maketrans('', '', '☐☒☑□■✓✔')))


def verify_native_writes(original, output_path, fields, target_ids, values, selections, written):
    """Raise before publishing a file if an actual write differs from its plan."""
    from ingestion.inventory import inventory_document
    observed = inventory_document(output_path)
    before = {source.source_id: source for source in original.sources}
    after = {source.source_id: source for source in observed.sources}
    targets = {target.target_id: target for target in original.targets}
    controls = {(target.coordinates, target.kind, target.control_index): target for target in observed.targets
                if target.control_index is not None and target.kind in MARKED_CONTROLS}
    allowed, allowed_sources, marked, control_sources = set(), set(), set(), set()
    # Paragraphs with an old Word input box: Word may or may not put a space
    # between the label and the box, so these compare without whitespace.
    box_sources = set()
    edits, replacements = {}, {}

    def failed():
        raise ValueError('Native read-back does not match the reviewed write plan; output cannot be published.')

    if not set(written) <= {field.field_index for field in fields}:
        failed()
    for field in fields:
        if field.field_index not in written:
            continue
        identifiers = target_ids.get(field.field_index, ())
        if not identifiers or any(identifier not in targets for identifier in identifiers):
            failed()
        native = [targets[identifier] for identifier in identifiers]
        allowed.update(_container(target.coordinates) for target in native)
        for target in native:
            allowed_sources.add(target.source_id)
            if before[target.source_id].parent_id in before:
                allowed_sources.add(before[target.source_id].parent_id)
            if target.kind == NativeTargetKind.BLANK_TEXT or target.text_span is not None:
                # Tab-separated label segments are views of the same paragraph.
                # They change with it; the paragraph itself is compared exactly.
                allowed_sources.update(source.source_id for source in before.values() if source.parent_id==target.source_id)
        if field.field_index not in values:
            failed()
        value = values[field.field_index]
        if field.options:
            labels = selections.get(field.field_index) or [choice_label(value) or value]
            if len(field.options) != len(native):
                failed()
            for option, target in zip(field.options, native, strict=True):
                expected = option.label in labels
                key = (target.coordinates, target.kind, target.control_index)
                marked.add(key)
                if target.kind == NativeTargetKind.BLANK_TEXT:
                    source = after.get(target.source_id)
                    if source is None:
                        failed()
                    actual = source.text.strip() in {'☒', '☑', 'X', 'x'}
                    if not expected and source.text.strip() not in {'', '☐', '□'}:
                        failed()
                    if expected and not actual:
                        failed()
                else:
                    children = {source.source_id for source in before.values() if source.parent_id==target.source_id}
                    control_sources.update(children or {target.source_id})
                    allowed_sources.update(children)
                    current = controls.get(key)
                    if current is None:
                        failed()
                    actual = current.current_selected
                    if target.kind == NativeTargetKind.CONTENT_CONTROL_ITEM and expected:
                        # Choosing a list item writes that item's text into the control's range.
                        if target.text_span is None or not target.label:
                            failed()
                        start, end, _ = target.text_span
                        edits.setdefault(target.source_id, []).append((start, end, target.label))
                if actual != expected:
                    failed()
        else:
            if len(native) != 1:
                failed()
            target = native[0]
            source = after.get(target.source_id)
            if source is None or ' '.join(value.split()) not in ' '.join(source.text.split()):
                failed()
            if target.text_span is None:
                replacement = (field.write_prefix or '') + value
                if _text(source.text) != _text(replacement):
                    failed()
                replacements[target.source_id] = replacement
            else:
                start, end, _ = target.text_span
                edits.setdefault(target.source_id, []).append((start, end, value))
                if target.kind == NativeTargetKind.LEGACY_TEXT_FIELD:
                    box_sources.add(target.source_id)
    # A paragraph can hold boxes AND a written blank ("☐ Yes ☐ No ... agent: ____").
    # Its tab segments are views of that paragraph: the paragraph is compared
    # exactly below (box glyphs aside, their states are checked above), so a
    # segment that changed with it needs no second, stricter comparison.
    written_paragraphs = set(edits) | set(replacements)
    marked_paragraphs = {before[identifier].parent_id for identifier in control_sources}
    for identifier in set(edits) | control_sources:
        if identifier not in written_paragraphs and before[identifier].parent_id in written_paragraphs:
            continue
        expected = replacements.get(identifier, before[identifier].text)
        for start, end, value in sorted(edits.get(identifier, ()), reverse=True):
            expected = expected[:start] + value + expected[end:]
        if identifier in control_sources or identifier in marked_paragraphs:
            same = _unmarked(expected) == _unmarked(after[identifier].text)
        elif identifier in box_sources:
            same = re.sub(r'\s+', '', expected) == re.sub(r'\s+', '', after[identifier].text)
        else:
            same = _text(expected) == _text(after[identifier].text)
        if not same:
            failed()
    for identifier, source in before.items():
        current = after.get(identifier)
        if current is not None and (source.coordinates != current.coordinates
                or source.column_span != current.column_span or source.row_span != current.row_span):
            failed()
        if identifier not in allowed_sources:
            if current is None or source.text != current.text:
                failed()
    for target in original.targets:
        key = (target.coordinates, target.kind, target.control_index)
        if target.control_index is not None and target.kind in MARKED_CONTROLS and key not in marked:
            if key not in controls or controls[key].current_selected != target.current_selected:
                failed()
    for identifier, source in after.items():
        if identifier not in before and source.text.strip() and _container(source.coordinates) not in allowed:
            failed()
    return observed
