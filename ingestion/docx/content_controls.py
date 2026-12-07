"""Word content controls: see through wrapping controls, and read or fill them.

A content control (``<w:sdt>``) is Word's modern input field: a grey box with a
placeholder such as "Click or tap here to enter text.", a dropdown or a date
picker. Some forms wrap **whole table cells or body paragraphs** in such a
control. python-docx then no longer sees those cells and paragraphs at all, so
neither the reader nor the writer could reach them.

``unwrap_structural_controls`` lifts those wrappers out of the way when a file
is opened and remembers them; reader and writer then see ordinary cells and
paragraphs with the usual numbering. ``rewrap_structural_controls`` puts every
wrapper back around the same (possibly filled) elements just before a file is
saved, so the customer's form keeps its controls. Controls inside a cell's own
paragraphs (for example checkbox blocks) are not touched here.

Controls that hold text (plain text, rich text, date) and list controls
(dropdown, combo box) become answer locations (see ``ingestion/docx/inventory``).
A control showing its placeholder counts as empty.
"""

from dataclasses import dataclass, field
import copy

from docx.oxml.ns import qn

W14 = "{http://schemas.microsoft.com/office/word/2010/wordml}"
SDT, SDT_PR, SDT_CONTENT = qn("w:sdt"), qn("w:sdtPr"), qn("w:sdtContent")
TEXT_TYPES = {qn("w:text"), qn("w:richText"), qn("w:date")}
LIST_TYPES = {qn("w:dropDownList"), qn("w:comboBox")}
# Controls with their own editors; never written as text.
OTHER_TYPES = {W14 + "checkbox", qn("w:picture"), qn("w:docPartObj"), qn("w:docPartList"), qn("w:group"),
               qn("w:citation"), qn("w:bibliography"), qn("w:equation"), W14 + "entityPicker"}


@dataclass
class StructuralControl:
    """A control that wrapped cells or body blocks, lifted out of the way."""
    sdt: object = field(repr=False)          # the original <w:sdt>, now detached and empty
    children: list = field(repr=False)       # the elements it wrapped, now in its parent


def unwrap_structural_controls(document):
    """Lift controls that wrap table cells or body blocks; remember them on the document."""
    wrappers = []
    body = document.element.body
    candidates = [sdt for sdt in body.iter(SDT)
                  if sdt.getparent() is body or sdt.getparent().tag == qn("w:tr")]
    for sdt in candidates:
        content = sdt.find(SDT_CONTENT)
        children = list(content) if content is not None else []
        if not children:
            continue
        for child in children:
            sdt.addprevious(child)
        sdt.getparent().remove(sdt)
        wrappers.append(StructuralControl(sdt, children))
    # A lifted control is remembered on the element it wrapped (the first one).
    owners = {}
    for wrapper in wrappers:
        for child in wrapper.children:
            owners[child] = wrapper
    document._limbua_wrappers = wrappers
    document._limbua_owner = owners
    return wrappers


def rewrap_structural_controls(document):
    """Put every lifted control back around the same elements (call before saving)."""
    for wrapper in reversed(getattr(document, "_limbua_wrappers", [])):
        first = wrapper.children[0]
        first.addprevious(wrapper.sdt)
        content = wrapper.sdt.find(SDT_CONTENT)
        if content is None:
            content = wrapper.sdt.makeelement(SDT_CONTENT, {})
            wrapper.sdt.append(content)
        for child in wrapper.children:
            content.append(child)
    document._limbua_wrappers = []
    document._limbua_owner = {}


def control_type(sdt):
    """'text', 'list' or None (checkbox, picture and other controls with their own editor)."""
    properties = sdt.find(SDT_PR)
    if properties is None:
        return None
    tags = {child.tag for child in properties}
    if tags & OTHER_TYPES:
        return None
    if tags & LIST_TYPES:
        return "list"
    # A control without a type element is a rich-text control.
    return "text"


def showing_placeholder(sdt):
    properties = sdt.find(SDT_PR)
    return properties is not None and properties.find(qn("w:showingPlcHdr")) is not None


def list_items(sdt):
    """The display texts of a dropdown or combo box, without its empty first entry."""
    properties = sdt.find(SDT_PR)
    items = []
    for kind in LIST_TYPES:
        container = properties.find(kind) if properties is not None else None
        if container is None:
            continue
        for item in container.findall(qn("w:listItem")):
            text = item.get(qn("w:displayText")) or item.get(qn("w:value")) or ""
            if text.strip():
                items.append(text)
    return items


def paragraph_controls(paragraph, document):
    """The text and list controls answered in this paragraph, in a fixed order.

    Returns (sdt, holders) pairs: ``holders`` are the elements whose runs show
    the control's text. A lifted control that wrapped this paragraph, or the
    cell holding it, comes first (only for its first paragraph); then the
    controls placed inside the paragraph. Reader and writer both use this
    function, so a control's number means the same control in both.
    """
    result = []
    owners = getattr(document, "_limbua_owner", {})
    parent = paragraph.getparent()
    wrapper = owners.get(paragraph) or (owners.get(parent) if parent is not None and parent.tag == qn("w:tc") else None)
    if wrapper is not None and control_type(wrapper.sdt) is not None:
        if parent is not None and parent.tag == qn("w:tc") and owners.get(parent) is wrapper:
            holders = [child for child in parent if child.tag == qn("w:p")]
        else:
            holders = [child for child in wrapper.children if child.tag == qn("w:p")]
        if holders and holders[0] is paragraph:
            result.append((wrapper.sdt, holders))
    for sdt in inline_controls(paragraph):
        content = sdt.find(SDT_CONTENT)
        if content is not None:
            result.append((sdt, [content]))
    return result


def inline_controls(paragraph):
    """Text and list controls placed inside a paragraph, in order."""
    return [child for child in paragraph if child.tag == SDT and control_type(child) is not None]


def set_control_text(sdt, runs_parent_elements, value):
    """Replace the visible text of a control with ``value`` and end placeholder display.

    ``runs_parent_elements`` are the elements whose runs show the control's text
    (its content for an inline control, or the lifted cell/paragraphs).
    Formatting of the first run is kept, without the placeholder style.
    """
    runs = [run for element in runs_parent_elements for run in element.iter(qn("w:r"))]
    if not runs:
        return False
    first = runs[0]
    keep = copy.deepcopy(first)
    for child in list(keep):
        if child.tag != qn("w:rPr"):
            keep.remove(child)
    properties = keep.find(qn("w:rPr"))
    if properties is not None:
        for style in properties.findall(qn("w:rStyle")):
            properties.remove(style)
    for number, line in enumerate(value.split("\n")):
        if number:
            keep.append(keep.makeelement(qn("w:br"), {}))   # keep the value's line breaks
        text = keep.makeelement(qn("w:t"), {})
        text.text = line
        text.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        keep.append(text)
    first.addprevious(keep)
    for run in runs:
        run.getparent().remove(run)
    marker = sdt.find(SDT_PR).find(qn("w:showingPlcHdr"))
    if marker is not None:
        marker.getparent().remove(marker)
    return True


def control_text(holders):
    return "".join(node.text or "" for holder in holders for node in holder.iter(qn("w:t")))


def is_empty(sdt, holders):
    """No answer yet: the placeholder is shown or the control holds no text."""
    return showing_placeholder(sdt) or not control_text(holders).strip()
