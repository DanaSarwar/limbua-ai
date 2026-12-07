"""Temporary green/red native shading, removed before customer download.

Colours identify initial suggestions and detected unresolved targets. They are
not confidence guarantees or a live count of the employee's completed answers.
Each generated colour records the original shading/fill, so cleanup preserves
customer formatting even after the office editor moves paragraphs or cells.
"""

from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from lxml import etree
from openpyxl.utils.cell import get_column_letter

from filling.review_comments import (
    PackageEdit, add_sheet_comments, add_word_comments, strip_sheet_comments, strip_word_comments,
)
from ingestion.docx.package import document_xml_bytes, open_docx_document
from ingestion.xlsx.package import SPREADSHEET_NAMESPACE, styles_part_path, worksheet_part_path
from models.review import ProposalStatus


S = "{" + SPREADSHEET_NAMESPACE + "}"


@dataclass
class ReviewMarkup:
    # Temporary formatting provenance, never company knowledge.
    originals: dict[str, bytes | None] = field(default_factory=dict, repr=False)
    apply_fills: dict[str, str | None] = field(default_factory=dict, repr=False)
    _used: set[str] = field(default_factory=set, repr=False)
    _colours: dict[tuple[str, bytes | None, str | None], str] = field(default_factory=dict, repr=False)

    def colour(self, status: str, original: bytes | None, apply_fill: str | None = None) -> str:
        key = (status, original, apply_fill)
        if key in self._colours:
            return self._colours[key]
        base = (211, 234, 218) if status == "suggested" else (235, 210, 210)
        for index in range(8000):
            offsets = (index // 400, index // 20 % 20, index % 20)
            colour = "".join(f"{channel + offset:02X}" for channel, offset in zip(base, offsets))
            if colour not in self._used:
                self._used.add(colour)
                self.originals[colour] = original
                self.apply_fills[colour] = apply_fill
                self._colours[key] = colour
                return colour
        raise ValueError("Too many distinct review backgrounds.")


def _xml(data):
    return etree.fromstring(data, parser=etree.XMLParser(resolve_entities=False, no_network=True))


def _bytes(root):
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def _copy_package(source: Path, destination: Path, replacements: dict[str, bytes], removed: set[str] = frozenset()):
    """Copy a package, replacing, adding (new names in `replacements`) or dropping parts."""
    with ZipFile(source) as original, ZipFile(destination, "x", ZIP_DEFLATED) as output:
        names = set()
        for member in original.infolist():
            if member.filename in removed:
                continue
            names.add(member.filename)
            output.writestr(member, replacements.get(member.filename, original.read(member)))
        for name, data in replacements.items():
            if name not in names and name not in removed:
                output.writestr(name, data)


def _statuses(prepared):
    rows = {row.field_index: row for row in prepared.fields}
    for item in prepared._plan.fields:
        row = rows[item.field_index]
        if row.status in {ProposalStatus.PRESERVED, ProposalStatus.NOT_APPLICABLE}:
            continue
        yield item, "suggested" if row.status == ProposalStatus.PROPOSED else "attention"


def _docx_node(document, location):
    if location.paragraph_index is not None:
        return document.paragraphs[location.paragraph_index]._p
    if None in (location.table_index, location.row_index, location.cell_index):
        return None
    cell = document.tables[location.table_index].rows[location.row_index].cells[location.cell_index]
    paragraph = getattr(location, "cell_paragraph_index", None)
    return cell.paragraphs[paragraph]._p if paragraph is not None else cell._tc


def _first_location(item):
    """Where a question's note goes: its answer area, or the first of its options."""
    return (item.options or [item])[0]


def _mark_docx(source, destination, prepared, notes):
    # Same view as the reader, so field locations match; controls are restored below.
    document = open_docx_document(source)
    with ZipFile(source) as package:
        used = {value.upper() for member in package.namelist()
                if member.startswith("word/") and member.endswith(".xml")
                for node in _xml(package.read(member)).iter()
                for key, value in node.attrib.items() if key == qn("w:fill")}
    markup = ReviewMarkup(_used=used)
    locations = {}
    for item, status in _statuses(prepared):
        for location in item.options or [item]:
            node = _docx_node(document, location)
            if node is not None:
                # A container with both supported and unresolved fields stays red.
                locations[node] = "attention" if "attention" in {status, locations.get(node)} else status
    for node, status in locations.items():
        properties = node.get_or_add_tcPr() if node.tag == qn("w:tc") else node.get_or_add_pPr()
        previous = properties.find(qn("w:shd"))
        original = etree.tostring(previous) if previous is not None else None
        colour = markup.colour(status, original)
        if previous is not None:
            properties.remove(previous)
        shading = OxmlElement("w:shd")
        for key, value in {"val": "clear", "color": "auto", "fill": colour}.items():
            shading.set(qn(f"w:{key}"), value)
        properties.append(shading)
    with ZipFile(source) as package:
        edit = PackageEdit(lambda member: package.read(member) if member in package.namelist() else None)
        anchored = {}
        for item, _status in _statuses(prepared):
            if notes.get(item.field_index) and (node := _docx_node(document, _first_location(item))) is not None:
                # Several questions in one cell share one comment.
                anchored.setdefault(node, []).append(notes[item.field_index])
        add_word_comments(edit, [(node, "\n\n".join(texts)) for node, texts in anchored.items()])
    edit.put("word/document.xml", document_xml_bytes(document, _bytes))
    _copy_package(source, destination, edit.parts)
    return markup


def _mark_xlsx(source, destination, prepared, notes):
    with ZipFile(source) as package:
        style_path = styles_part_path(package)
        styles = _xml(package.read(style_path))
        fills = styles.find(S + "fills")
        formats = styles.find(S + "cellXfs")
        if fills is None or formats is None:
            raise ValueError("Workbook styles are unavailable for review shading.")
        markup = ReviewMarkup(_used={node.get("rgb", "")[-6:].upper()
                                    for node in styles.iter() if node.get("rgb")})
        sheet_targets = {}
        for item, status in _statuses(prepared):
            if None in (item.sheet_index, item.row_index, item.column_index):
                continue
            coordinate = f"{get_column_letter(item.column_index + 1)}{item.row_index + 1}"
            targets = sheet_targets.setdefault(item.sheet_index, {})
            targets[coordinate] = "attention" if "attention" in {status, targets.get(coordinate)} else status
        replacements = {}
        for sheet_index, targets in sheet_targets.items():
            member = worksheet_part_path(package, sheet_index)
            root = _xml(package.read(member))
            for cell in root.iter(S + "c"):
                status = targets.get(cell.get("r"))
                if status is None or cell.find(S + "f") is not None:
                    continue
                original_format = formats[int(cell.get("s", "0"))]
                original_fill = fills[int(original_format.get("fillId", "0"))]
                colour = markup.colour(status, etree.tostring(original_fill), original_format.get("applyFill"))
                fill = etree.Element(S + "fill")
                pattern = etree.SubElement(fill, S + "patternFill", patternType="solid")
                etree.SubElement(pattern, S + "fgColor", rgb="FF" + colour)
                etree.SubElement(pattern, S + "bgColor", indexed="64")
                fill_index = len(fills)
                fills.append(fill)
                clone = deepcopy(original_format)
                clone.set("fillId", str(fill_index))
                clone.set("applyFill", "1")
                cell.set("s", str(len(formats)))
                formats.append(clone)
            replacements[member] = _bytes(root)
        fills.set("count", str(len(fills)))
        formats.set("count", str(len(formats)))
        replacements[style_path] = _bytes(styles)
        edit = PackageEdit(lambda member: package.read(member) if member in package.namelist() else None,
                           parts=replacements)
        sheet_notes = {}
        for item, _status in _statuses(prepared):
            location = _first_location(item)
            if notes.get(item.field_index) and None not in (location.sheet_index, location.row_index, location.column_index):
                coordinate = f"{get_column_letter(location.column_index + 1)}{location.row_index + 1}"
                cell_notes = sheet_notes.setdefault(location.sheet_index, {})
                cell_notes[coordinate] = "\n\n".join(filter(None, [cell_notes.get(coordinate), notes[item.field_index]]))
        for sheet_index, cell_notes in sheet_notes.items():
            add_sheet_comments(edit, worksheet_part_path(package, sheet_index), cell_notes, package.namelist())
    _copy_package(source, destination, edit.parts)
    return markup


def mark_review_draft(source: Path, destination: Path, prepared, notes: dict[int, str] | None = None) -> ReviewMarkup:
    """Shade detected native targets on a new temporary draft only, with each
    question's review note (keyed by field index) as a comment beside it."""
    if source.suffix == ".docx":
        return _mark_docx(source, destination, prepared, notes or {})
    return _mark_xlsx(source, destination, prepared, notes or {})


def clean_review_markup(source: Path, destination: Path, markup: ReviewMarkup) -> None:
    """Restore initial backgrounds and remove our review notes, retaining employee text/style changes."""
    with ZipFile(source) as package:
        members = package.namelist()
        edit = PackageEdit(lambda member: package.read(member) if member in members else None)
        if source.suffix == ".docx":
            strip_word_comments(edit, members)
        else:
            strip_sheet_comments(edit, members)
        replacements = edit.parts
        for member in members:
            if member in edit.removed:
                continue
            if source.suffix == ".docx" and member.startswith("word/") and member.endswith(".xml"):
                root = _xml(edit.get(member))
                changed = False
                for shading in list(root.iter(qn("w:shd"))):
                    colour = shading.get(qn("w:fill"), "").upper()
                    if colour not in markup.originals:
                        continue
                    parent = shading.getparent()
                    previous = markup.originals[colour]
                    if previous is None:
                        parent.remove(shading)
                    else:
                        parent.replace(shading, _xml(previous))
                    changed = True
                if changed:
                    replacements[member] = _bytes(root)
            elif source.suffix == ".xlsx" and member == styles_part_path(package):
                root = _xml(edit.get(member))
                flags = {}
                for index, fill in enumerate(list(root.find(S + "fills"))):
                    foreground = fill.find(".//" + S + "fgColor")
                    colour = foreground.get("rgb", "")[-6:].upper() if foreground is not None else ""
                    if colour in markup.originals:
                        flags[index] = markup.apply_fills[colour]
                        fill.getparent().replace(fill, _xml(markup.originals[colour]))
                for cell_format in root.find(S + "cellXfs"):
                    index = int(cell_format.get("fillId", "0"))
                    if index in flags:
                        if flags[index] is None:
                            cell_format.attrib.pop("applyFill", None)
                        else:
                            cell_format.set("applyFill", flags[index])
                replacements[member] = _bytes(root)
    _copy_package(source, destination, replacements, edit.removed)
