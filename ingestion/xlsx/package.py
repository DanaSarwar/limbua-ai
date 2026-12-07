"""Small XLSX-package helpers that preserve true stored-cell state.

openpyxl exposes a hyperlink target as ``cell.value`` even when the worksheet
XML contains no stored value. Reading that distinction lets the filler replace
an empty hyperlink placeholder without treating a real existing answer as
blank.
"""

import posixpath
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

OFFICE_RELATIONSHIP_NAMESPACE = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
)
PACKAGE_RELATIONSHIP_NAMESPACE = (
    "http://schemas.openxmlformats.org/package/2006/relationships"
)
SPREADSHEET_NAMESPACE = (
    "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
)


def worksheet_part_path(package: ZipFile, sheet_index: int) -> str:
    """Resolve one zero-based sheet index to its worksheet XML part."""
    workbook_root = ElementTree.fromstring(package.read("xl/workbook.xml"))
    sheets = workbook_root.findall(f".//{{{SPREADSHEET_NAMESPACE}}}sheet")
    try:
        relationship_id = sheets[sheet_index].attrib[
            f"{{{OFFICE_RELATIONSHIP_NAMESPACE}}}id"
        ]
    except IndexError as error:
        raise ValueError("XLSX sheet index points outside the workbook.") from error

    relationships_root = ElementTree.fromstring(
        package.read("xl/_rels/workbook.xml.rels")
    )
    targets = {
        relationship.attrib["Id"]: relationship.attrib["Target"]
        for relationship in relationships_root.findall(
            f"{{{PACKAGE_RELATIONSHIP_NAMESPACE}}}Relationship"
        )
    }
    try:
        target = targets[relationship_id]
    except KeyError as error:
        raise ValueError("XLSX worksheet relationship is missing.") from error

    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join("xl", target))


def styles_part_path(package: ZipFile) -> str:
    """Resolve the workbook's single style table through its relationship."""
    relationships = ElementTree.fromstring(package.read("xl/_rels/workbook.xml.rels"))
    targets = [item.attrib["Target"] for item in relationships
               if item.attrib.get("Type") == f"{OFFICE_RELATIONSHIP_NAMESPACE}/styles"]
    if len(targets) != 1:
        raise ValueError("XLSX needs one existing style table to retain a writing line.")
    target = targets[0]
    return target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("xl", target))


def stored_content_coordinates(
        input_path: str | Path,
        sheet_index: int,
) -> set[str]:
    """Return cells whose worksheet XML stores a real value or formula."""
    with ZipFile(input_path) as package:
        worksheet_path = worksheet_part_path(package, sheet_index)
        worksheet_root = ElementTree.fromstring(package.read(worksheet_path))

    stored_coordinates: set[str] = set()
    for cell in worksheet_root.findall(
            f".//{{{SPREADSHEET_NAMESPACE}}}c"
    ):
        coordinate = cell.attrib.get("r")
        if not coordinate:
            continue
        has_formula = cell.find(f"{{{SPREADSHEET_NAMESPACE}}}f") is not None
        stored_text = "".join(
            text_node.text or ""
            for text_node in cell.findall(
                f".//{{{SPREADSHEET_NAMESPACE}}}v"
            ) + cell.findall(f".//{{{SPREADSHEET_NAMESPACE}}}t")
        )
        if has_formula or stored_text.strip():
            stored_coordinates.add(coordinate)
    return stored_coordinates


# Excel's in-cell checkbox (Microsoft 365): a TRUE/FALSE cell whose style carries
# a cell-control extension that points to a "Checkbox" feature property bag.
CELL_CONTROL_URI = "{C7286773-470A-42A8-94C5-96B5CB345126}"


# Fewer plain TRUE/FALSE cells than this on a sheet are typed answers, not a checkbox form.
PLAIN_CHECKBOX_GROUP = 3


def checkbox_coordinates(input_path: str | Path, sheet_index: int) -> set[str]:
    """Cells of this sheet that are checkboxes.

    Excel's in-cell checkboxes are TRUE/FALSE cells with a checkbox format. A
    workbook exported from Google Sheets loses that format: its checkboxes are
    plain TRUE/FALSE value cells. Those count as boxes only when the sheet holds
    a group of them, as a checkbox form does; one or two typed TRUE/FALSE cells
    are existing answers and stay untouched. Formula results are never boxes.
    """
    with ZipFile(input_path) as package:
        bags = [name for name in package.namelist() if name.startswith("xl/featurePropertyBag/")]
        worksheet = ElementTree.fromstring(package.read(worksheet_part_path(package, sheet_index)))
        if not any(b'type="Checkbox"' in package.read(name) for name in bags):
            plain = {cell.get("r") for cell in worksheet.iter(f"{{{SPREADSHEET_NAMESPACE}}}c")
                     if cell.get("t") == "b" and cell.find(f"{{{SPREADSHEET_NAMESPACE}}}f") is None}
            return plain if len(plain) >= PLAIN_CHECKBOX_GROUP else set()
        styles = ElementTree.fromstring(package.read(styles_part_path(package)))
    formats = styles.find(f"{{{SPREADSHEET_NAMESPACE}}}cellXfs")
    if formats is None:
        return set()
    checkbox_styles = {index for index, xf in enumerate(formats)
                       if any(ext.get("uri") == CELL_CONTROL_URI for ext in xf.iter(f"{{{SPREADSHEET_NAMESPACE}}}ext"))}
    return {cell.get("r") for cell in worksheet.iter(f"{{{SPREADSHEET_NAMESPACE}}}c")
            if cell.get("t") == "b" and int(cell.get("s", "0")) in checkbox_styles}
