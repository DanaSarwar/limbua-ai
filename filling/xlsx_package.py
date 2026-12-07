"""Package-preserving XLSX text-cell write-back."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZIP_DEFLATED, ZipFile

from openpyxl.utils.cell import coordinate_from_string, column_index_from_string
from ingestion.xlsx.package import styles_part_path

SPREADSHEET_NAMESPACE = (
    "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
)
XML_NAMESPACE = "http://www.w3.org/XML/1998/namespace"

ElementTree.register_namespace("", SPREADSHEET_NAMESPACE)


def _cell_sort_key(coordinate: str) -> tuple[int, int]:
    column, row = coordinate_from_string(coordinate)
    return row, column_index_from_string(column)


def _get_or_create_cell(root, coordinate: str):
    """Return an existing cell or add it to sheetData in coordinate order."""
    for cell in root.findall(f".//{{{SPREADSHEET_NAMESPACE}}}c"):
        if cell.attrib.get("r") == coordinate:
            return cell

    _column, row_number = coordinate_from_string(coordinate)
    sheet_data = root.find(f"{{{SPREADSHEET_NAMESPACE}}}sheetData")
    if sheet_data is None:
        raise ValueError("XLSX worksheet has no sheetData element.")
    rows = list(sheet_data.findall(f"{{{SPREADSHEET_NAMESPACE}}}row"))
    row = next(
        (item for item in rows if int(item.attrib.get("r", "0")) == row_number),
        None,
    )
    if row is None:
        row = ElementTree.Element(
            f"{{{SPREADSHEET_NAMESPACE}}}row",
            {"r": str(row_number)},
        )
        insert_at = next(
            (
                index for index, item in enumerate(rows)
                if int(item.attrib.get("r", "0")) > row_number
            ),
            len(rows),
        )
        sheet_data.insert(insert_at, row)

    cell = ElementTree.Element(
        f"{{{SPREADSHEET_NAMESPACE}}}c",
        {"r": coordinate},
    )
    existing_cells = list(row.findall(f"{{{SPREADSHEET_NAMESPACE}}}c"))
    target_key = _cell_sort_key(coordinate)
    insert_at = next(
        (
            index for index, item in enumerate(existing_cells)
            if _cell_sort_key(item.attrib["r"]) > target_key
        ),
        len(existing_cells),
    )
    row.insert(insert_at, cell)
    return cell


def _updated_worksheet_xml(
        source_xml: bytes,
        values_by_coordinate: dict[str, str | bool],
        styles_by_coordinate: dict[str, int] | None = None,
) -> bytes:
    """Replace values in existing parser-proven worksheet cells.

    A ``bool`` value ticks or clears an in-cell checkbox: the cell stays a
    TRUE/FALSE cell with its checkbox style. Every other value is text.
    """
    root = ElementTree.fromstring(source_xml)
    for coordinate, value in values_by_coordinate.items():
        cell = _get_or_create_cell(root, coordinate)
        if styles_by_coordinate and coordinate in styles_by_coordinate:
            cell.set("s", str(styles_by_coordinate[coordinate]))
        for child in list(cell):
            if child.tag in {
                f"{{{SPREADSHEET_NAMESPACE}}}f",
                f"{{{SPREADSHEET_NAMESPACE}}}v",
                f"{{{SPREADSHEET_NAMESPACE}}}is",
            }:
                cell.remove(child)
        if isinstance(value, bool):
            cell.set("t", "b")
            ElementTree.SubElement(cell, f"{{{SPREADSHEET_NAMESPACE}}}v").text = "1" if value else "0"
            continue
        cell.set("t", "inlineStr")
        inline_string = ElementTree.SubElement(
            cell,
            f"{{{SPREADSHEET_NAMESPACE}}}is",
        )
        text = ElementTree.SubElement(
            inline_string,
            f"{{{SPREADSHEET_NAMESPACE}}}t",
        )
        if value != value.strip() or "\n" in value:
            text.set(f"{{{XML_NAMESPACE}}}space", "preserve")
        text.text = value

    return ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)


def _with_dotted_styles(source_xml: bytes, original_ids: set[int]) -> tuple[bytes, dict[int, int]]:
    """Append styles without reindexing or replacing any existing formatting."""
    root = ElementTree.fromstring(source_xml)
    borders = root.find(f"{{{SPREADSHEET_NAMESPACE}}}borders")
    formats = root.find(f"{{{SPREADSHEET_NAMESPACE}}}cellXfs")
    if borders is None or formats is None:
        raise ValueError("XLSX writing lines need existing border and cell-style tables.")
    original_formats = list(formats)
    replacements = {}
    for identifier in sorted(original_ids):
        if identifier < 0 or identifier >= len(original_formats):
            raise ValueError("XLSX answer cell references an unavailable style.")
        cell_format = deepcopy(original_formats[identifier])
        border_id = int(cell_format.get("borderId", "0"))
        if border_id < 0 or border_id >= len(borders):
            raise ValueError("XLSX answer style references an unavailable border.")
        border = deepcopy(borders[border_id])
        bottom = border.find(f"{{{SPREADSHEET_NAMESPACE}}}bottom")
        if bottom is None:
            bottom = ElementTree.Element(f"{{{SPREADSHEET_NAMESPACE}}}bottom")
            # bottom precedes diagonal/inside borders in the native format.
            insert_at = next((index for index, child in enumerate(border)
                if child.tag.rsplit('}', 1)[-1] in {'diagonal', 'vertical', 'horizontal'}), len(border))
            border.insert(insert_at, bottom)
        bottom.clear()
        bottom.set("style", "dotted")
        ElementTree.SubElement(bottom, f"{{{SPREADSHEET_NAMESPACE}}}color", {"rgb": "FF000000"})
        cell_format.set("borderId", str(len(borders)))
        cell_format.set("applyBorder", "1")
        replacements[identifier] = len(formats)
        borders.append(border)
        formats.append(cell_format)
    borders.set("count", str(len(borders)))
    formats.set("count", str(len(formats)))
    return ElementTree.tostring(root, encoding="utf-8", xml_declaration=True), replacements


def write_text_values_preserving_package(
        source_path: Path,
        destination_path: Path,
        values_by_part: dict[str, dict[str, str | bool]],
        *, line_cells_by_part: dict[str, set[str]] | None = None,
) -> None:
    """Update answer worksheets and necessary styles; preserve other parts."""
    with (
        ZipFile(source_path) as source_package,
        ZipFile(destination_path, "w", compression=ZIP_DEFLATED) as destination,
    ):
        styles_by_part = {}
        style_part, updated_styles = None, None
        if line_cells_by_part:
            originals = {}
            for part, coordinates in line_cells_by_part.items():
                sheet = ElementTree.fromstring(source_package.read(part))
                cells = {cell.get("r"): cell for cell in sheet.findall(f".//{{{SPREADSHEET_NAMESPACE}}}c")}
                originals[part] = {coordinate: int(cells[coordinate].get("s", "0")) for coordinate in coordinates}
            style_part = styles_part_path(source_package)
            updated_styles, replacements = _with_dotted_styles(source_package.read(style_part),
                {identifier for cells in originals.values() for identifier in cells.values()})
            styles_by_part = {part: {coordinate: replacements[identifier] for coordinate, identifier in cells.items()}
                              for part, cells in originals.items()}
        for source_info in source_package.infolist():
            data = source_package.read(source_info.filename)
            values = values_by_part.get(source_info.filename)
            if values:
                data = _updated_worksheet_xml(data, values, styles_by_part.get(source_info.filename))
            elif source_info.filename == style_part and updated_styles is not None:
                data = updated_styles
            destination.writestr(source_info, data)
