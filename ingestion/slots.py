"""Find the answer slots of a questionnaire and read what is written in them.

A *slot* is one place where an answer can go:

- a **text slot** is a Word table cell, a Word body paragraph or an Excel cell;
- a **choice slot** is one checkbox or marker such as ``( )``.

The slot list always comes from the *blank* form. Because the native readers
give every position a stable ID (for example ``t0.r4.c1`` = table 0, row 4,
cell 1), the same ID can be looked up in the blank form, the filled reference
and an engine output. Comparing the texts at that ID tells us what was added.
"""

from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from ingestion.inventory import inventory_document

TEXT_KINDS = {"blank_text", "label_end", "text_placeholder", "legacy_text_field", "content_control"}
CHOICE_KINDS = {"native_checkbox", "legacy_checkbox", "static_marker", "parenthesized_marker",
                "content_control_item"}

# Characters that only show a checkbox state. They are ignored when we look
# for added *text*, because checkbox answers are scored separately.
_CHECKBOX_GLYPHS = re.compile(r"[☐☒☑✓✔✗✘■□▢◻●○◯]")
_EMPTY_MARKER = re.compile(r"\(\s*[xX✓✔]?\s*\)")
_FILL_LINES = re.compile(r"[_…]{2,}|\.{3,}")


@dataclass(frozen=True)
class TextSlot:
    slot_id: str
    question: str
    region_id: str


@dataclass(frozen=True)
class ChoiceSlot:
    slot_id: str
    option: str
    region_id: str


@dataclass(frozen=True)
class ChoiceGroup:
    """All choice slots in one row or paragraph, scored as one question."""

    region_id: str
    question: str
    slots: tuple[ChoiceSlot, ...]


@dataclass(frozen=True)
class FormLayout:
    text_slots: tuple[TextSlot, ...]
    choice_groups: tuple[ChoiceGroup, ...]


@dataclass(frozen=True)
class FormValues:
    """What a file contains at each position: text per source, state per box."""

    texts: dict[str, str]
    selected: dict[str, bool]


def read_values(path: str | Path, *, same_sheet_as: str | Path | None = None) -> FormValues:
    """Read a filled file. For Excel, read the sheet that is active in ``same_sheet_as``.

    The native reader only looks at the sheet that was open when the file was
    saved. A person may have saved the filled copy while looking at another
    sheet, so we read a temporary copy that opens on the blank form's sheet.
    """
    path = Path(path)
    if same_sheet_as is not None and path.suffix.lower() == ".xlsx":
        wanted = _active_sheet(Path(same_sheet_as))
        if _active_sheet(path) != wanted:
            with TemporaryDirectory(prefix="limbua-scorecard-") as folder:
                copy = Path(folder) / path.name
                _copy_with_active_sheet(path, copy, wanted)
                return read_values(copy)
    inventory = inventory_document(path)
    texts = {source.source_id: source.text for source in inventory.sources if not source.hidden}
    selected = {target.target_id: target.current_selected for target in inventory.targets}
    return FormValues(texts, selected)


def _active_sheet(path: Path) -> int:
    with ZipFile(path) as package:
        workbook = package.read("xl/workbook.xml").decode("utf-8")
    match = re.search(r'activeTab="(\d+)"', workbook)
    return int(match.group(1)) if match else 0


def _copy_with_active_sheet(source: Path, destination: Path, sheet_index: int) -> None:
    """Copy an .xlsx, changing only which sheet it opens on (workbook.xml activeTab)."""
    with ZipFile(source) as original, ZipFile(destination, "w") as copy:
        for item in original.infolist():
            data = original.read(item.filename)
            if item.filename == "xl/workbook.xml":
                text = data.decode("utf-8")
                if 'activeTab="' in text:
                    text = re.sub(r'activeTab="\d+"', f'activeTab="{sheet_index}"', text)
                else:
                    text = text.replace("<workbookView ", f'<workbookView activeTab="{sheet_index}" ', 1)
                data = text.encode("utf-8")
            copy.writestr(item, data)


def read_layout(blank_path: str | Path) -> FormLayout:
    """List every text and choice slot of a blank form, in document order."""
    inventory = inventory_document(blank_path)
    sources = {source.source_id: source for source in inventory.sources}
    region_of_target = {target_id: region.region_id
                        for region in inventory.regions for target_id in region.target_ids}
    sources_of_region = {region.region_id: region.source_ids for region in inventory.regions}

    prompts = _placeholder_prompts(inventory.targets)
    text_slots: dict[str, TextSlot] = {}
    choices_by_region: dict[str, list[ChoiceSlot]] = {}
    for target in inventory.targets:
        if not target.writable or target.target_id not in region_of_target:
            continue
        region_id = region_of_target[target.target_id]
        kind = target.kind.value
        if kind in TEXT_KINDS:
            slot_id = text_slot_id(target.source_id, sources)
            if slot_id not in text_slots:
                question = _nearest_label(slot_id, sources_of_region[region_id], sources, prompts)
                text_slots[slot_id] = TextSlot(slot_id, question, region_id)
        elif kind in CHOICE_KINDS:
            option = (target.label or "").strip()
            choices_by_region.setdefault(region_id, []).append(ChoiceSlot(target.target_id, option, region_id))

    groups = tuple(
        ChoiceGroup(region_id, _region_text(sources_of_region[region_id], sources), tuple(slots))
        for region_id, slots in choices_by_region.items())
    return FormLayout(tuple(text_slots.values()), groups)


def added_text(before: str, after: str) -> str:
    """Return the text that was written into a slot, without the original label.

    Words are compared, not characters, so an answer that shares letters with
    the label is not cut into pieces. Checkbox glyphs and fill lines such as
    ``_____`` are ignored.
    """
    old_words = _clean(before).split()
    new_words = _clean(after).split()
    added = []
    matcher = SequenceMatcher(None, old_words, new_words, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        inserted = new_words[j1:j2]
        # "Name:" became "Name:Wolkenbohne" (no space typed): keep only "Wolkenbohne".
        if tag == "replace" and i2 - i1 == 1 and inserted and inserted[0].startswith(old_words[i1]):
            inserted = [inserted[0][len(old_words[i1]):], *inserted[1:]]
        added.extend(word for word in inserted if word)
    return " ".join(added).strip(" :;,-")


def text_at(values: FormValues, slot_id: str) -> str:
    return values.texts.get(slot_id, "")


def _clean(text: str) -> str:
    text = _CHECKBOX_GLYPHS.sub(" ", text)
    text = _EMPTY_MARKER.sub(" ", text)
    return _FILL_LINES.sub(" ", text)


def text_slot_id(source_id: str, sources) -> str:
    """Use the whole Word cell, so it does not matter which paragraph was typed in."""
    parent = sources[source_id].parent_id
    return parent if parent in sources else source_id


def _leaf_sources(source_ids, sources):
    """Skip a cell when its own paragraphs are listed too, to avoid repeated text."""
    parents = {sources[identifier].parent_id for identifier in source_ids}
    return [sources[identifier] for identifier in source_ids
            if identifier not in parents and not sources[identifier].hidden]


def _region_text(source_ids, sources, limit=160) -> str:
    texts = []
    for source in _leaf_sources(source_ids, sources):
        text = " ".join(_clean(source.text).split())
        if text and text not in texts:
            texts.append(text)
    return " | ".join(texts)[:limit]


def _placeholder_prompts(targets) -> dict[str, list[str]]:
    """Per source, the prompts its empty content controls show ("Click here to enter text.").

    A prompt is part of the blank form, not the question, so labels skip it.
    """
    prompts: dict[str, list[str]] = {}
    for target in targets:
        if target.kind.value == "content_control" and not target.current_selected and target.text_span:
            prompts.setdefault(target.source_id, []).append(target.text_span[2])
    return prompts


def _without_prompts(source_ids, text: str, prompts) -> str:
    for source_id in source_ids:
        for prompt in prompts.get(source_id, ()):
            text = text.replace(prompt, " ", 1)
    return " ".join(_clean(text).split())


def _nearest_label(slot_id: str, region_source_ids, sources, prompts=None, limit=120) -> str:
    """The slot's own label text, or the closest text before it in its row."""
    prompts = prompts or {}
    inside = [source_id for source_id, source in sources.items()
              if source_id == slot_id or source.parent_id == slot_id]
    own = _without_prompts(inside, sources[slot_id].text, prompts)
    if own:
        return own[:limit]
    leaves = _leaf_sources(region_source_ids, sources)
    before, after = [], []
    reached = False
    for source in leaves:
        inside_slot = source.source_id == slot_id or source.parent_id == slot_id
        if inside_slot:
            reached = True
            continue
        text = _without_prompts([source.source_id], source.text, prompts)
        if text:
            (after if reached else before).append(text)
    if before:
        return before[-1][:limit]
    if after:
        return after[0][:limit]
    return ""
