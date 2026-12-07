"""Review notes as native comments in the temporary draft, removed before export.

The office editor shows each note beside its answer, so the review needs no
separate question panel. Every note is written under one fixed author name.
Cleanup finds notes by that name, because the editor renumbers and rewrites
comment parts when it saves. Comments the employee writes stay in the file,
except replies to our notes, which belong to the review conversation.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
import posixpath
import re

from lxml import etree


REVIEW_AUTHOR = "Limbua AI"
MAX_NOTE_CHARACTERS = 1500

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
RELS = "http://schemas.openxmlformats.org/package/2006/relationships"
TYPES = "http://schemas.openxmlformats.org/package/2006/content-types"
COMMENTS_RELATIONSHIP = R + "/comments"
VML_RELATIONSHIP = R + "/vmlDrawing"
# Newer Excel files (and ONLYOFFICE's saves) keep notes as threaded comments with a person list.
THREAD_RELATIONSHIP = "http://schemas.microsoft.com/office/2017/10/relationships/threadedComment"
PERSON_RELATIONSHIP = "http://schemas.microsoft.com/office/2017/10/relationships/person"
WORD_COMMENTS_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml"
SHEET_COMMENTS_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.comments+xml"
VML_TYPE = "application/vnd.openxmlformats-officedocument.vmlDrawing"
# Word keeps extra comment details (replies, done state, people) in these parts.
WORD_COMMENT_PARTS = ("commentsExtended", "commentsIds", "commentsExtensible", "people")
# Characters XML 1.0 cannot hold; a note never needs them.
_INVALID_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")


def clean_note(text: str) -> str:
    """A short, XML-safe note."""
    return _INVALID_XML.sub("", text).strip()[:MAX_NOTE_CHARACTERS]


def _xml(data: bytes):
    return etree.fromstring(data, parser=etree.XMLParser(resolve_entities=False, no_network=True))


def _bytes(root) -> bytes:
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def _local(node) -> str:
    return etree.QName(node).localname if isinstance(node.tag, str) else ""


def _attribute(node, name: str) -> str | None:
    """An attribute by local name, whatever namespace prefix the editor chose."""
    for key, value in node.attrib.items():
        if etree.QName(key).localname == name:
            return value
    return None


@dataclass
class PackageEdit:
    """Changes to an office package: replaced or new parts, and parts to drop."""
    read: object  # callable(member) -> bytes | None
    parts: dict[str, bytes] = field(default_factory=dict)
    removed: set[str] = field(default_factory=set)

    def get(self, member: str) -> bytes | None:
        if member in self.removed:
            return None
        return self.parts[member] if member in self.parts else self.read(member)

    def put(self, member: str, data: bytes) -> None:
        self.parts[member] = data
        self.removed.discard(member)

    def drop(self, member: str) -> None:
        self.parts.pop(member, None)
        self.removed.add(member)


def _rels_path(member: str) -> str:
    directory, name = posixpath.split(member)
    return posixpath.join(directory, "_rels", name + ".rels")


def _target(member: str, target: str) -> str:
    """The package path a relationship of `member` points to."""
    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join(posixpath.dirname(member), target))


def _relationships(edit: PackageEdit, member: str):
    data = edit.get(_rels_path(member))
    return _xml(data) if data else etree.Element("{%s}Relationships" % RELS, nsmap={None: RELS})


def _related(edit: PackageEdit, member: str, kind: str) -> list[tuple[str, str]]:
    """(relationship id, part path) of every relationship of one kind."""
    root = _relationships(edit, member)
    return [(node.get("Id"), _target(member, node.get("Target", ""))) for node in root
            if node.get("Type") == kind and node.get("TargetMode") != "External"]


def _add_relationship(edit: PackageEdit, member: str, kind: str, part: str) -> str:
    root = _relationships(edit, member)
    used = {node.get("Id") for node in root}
    identifier = next(f"rIdLimbua{index}" for index in range(1, 10000) if f"rIdLimbua{index}" not in used)
    relationship = etree.SubElement(root, "{%s}Relationship" % RELS)
    relationship.set("Id", identifier)
    relationship.set("Type", kind)
    relationship.set("Target", posixpath.relpath(part, posixpath.dirname(member)))
    edit.put(_rels_path(member), _bytes(root))
    return identifier


def _remove_relationship(edit: PackageEdit, member: str, identifier: str) -> None:
    root = _relationships(edit, member)
    for node in list(root):
        if node.get("Id") == identifier:
            root.remove(node)
    edit.put(_rels_path(member), _bytes(root))


def _set_override(edit: PackageEdit, part: str, content_type: str | None) -> None:
    """Add (or with None remove) a part's content type."""
    root = _xml(edit.get("[Content_Types].xml"))
    for node in list(root):
        if _local(node) == "Override" and node.get("PartName") == "/" + part:
            root.remove(node)
    if content_type:
        override = etree.SubElement(root, "{%s}Override" % TYPES)
        override.set("PartName", "/" + part)
        override.set("ContentType", content_type)
    edit.put("[Content_Types].xml", _bytes(root))


def _ensure_default(edit: PackageEdit, extension: str, content_type: str) -> None:
    root = _xml(edit.get("[Content_Types].xml"))
    if any(_local(node) == "Default" and node.get("Extension", "").casefold() == extension for node in root):
        return
    default = etree.Element("{%s}Default" % TYPES)
    default.set("Extension", extension)
    default.set("ContentType", content_type)
    root.insert(0, default)
    edit.put("[Content_Types].xml", _bytes(root))


def _drop_part(edit: PackageEdit, owner: str, identifier: str, part: str) -> None:
    _remove_relationship(edit, owner, identifier)
    _set_override(edit, part, None)
    edit.drop(part)
    edit.drop(_rels_path(part))


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


# ---- Word ----

def _word_note(identifier: int, text: str):
    comment = etree.Element("{%s}comment" % W)
    for key, value in {"id": str(identifier), "author": REVIEW_AUTHOR, "date": _now(), "initials": "AI"}.items():
        comment.set("{%s}%s" % (W, key), value)
    for line in text.splitlines() or [""]:
        run = etree.SubElement(etree.SubElement(comment, "{%s}p" % W), "{%s}r" % W)
        words = etree.SubElement(run, "{%s}t" % W)
        words.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        words.text = line
    return comment


def _has_text(node) -> bool:
    return any((text.text or "").strip() for text in node.iter("{%s}t" % W))


def _anchor_paragraph(node):
    """Comments anchor to a paragraph; a table cell uses its first one.

    An empty answer area has nothing to highlight, so its comment would be hard
    to find. It then anchors to the question beside it: the cell to the left, or
    the paragraph before.
    """
    if not _has_text(node):
        sibling = node.getprevious()
        while sibling is not None and _local(sibling) != _local(node):
            sibling = sibling.getprevious()
        if sibling is not None and _has_text(sibling):
            node = sibling
    if _local(node) == "p":
        return node
    return next((child for child in node.iter("{%s}p" % W) if _has_text(child)),
                next((child for child in node.iter("{%s}p" % W)), None))


def add_word_comments(edit: PackageEdit, notes: list[tuple[object, str]]) -> None:
    """Anchor one comment to each (paragraph or cell, note) in the in-memory document tree.

    The caller writes the changed document part; this adds the comment part itself.
    """
    notes = [(paragraph, note) for node, raw in notes
             if (paragraph := _anchor_paragraph(node)) is not None and (note := clean_note(raw))]
    if not notes:
        return
    document = "word/document.xml"
    existing = _related(edit, document, COMMENTS_RELATIONSHIP)
    part = existing[0][1] if existing else "word/comments.xml"
    if existing:
        comments = _xml(edit.get(part))
    else:
        comments = etree.Element("{%s}comments" % W, nsmap={"w": W})
    used = [int(value) for node in comments.iter("{%s}comment" % W)
            if (value := _attribute(node, "id") or "").lstrip("-").isdigit()]
    next_id = max(used, default=-1) + 1
    for offset, (paragraph, text) in enumerate(notes):
        identifier = str(next_id + offset)
        comments.append(_word_note(next_id + offset, text))
        start = etree.Element("{%s}commentRangeStart" % W)
        start.set("{%s}id" % W, identifier)
        properties = paragraph.find("{%s}pPr" % W)
        paragraph.insert(paragraph.index(properties) + 1 if properties is not None else 0, start)
        end = etree.SubElement(paragraph, "{%s}commentRangeEnd" % W)
        end.set("{%s}id" % W, identifier)
        reference = etree.SubElement(etree.SubElement(paragraph, "{%s}r" % W), "{%s}commentReference" % W)
        reference.set("{%s}id" % W, identifier)
    edit.put(part, _bytes(comments))
    if not existing:
        _add_relationship(edit, document, COMMENTS_RELATIONSHIP, part)
        _set_override(edit, part, WORD_COMMENTS_TYPE)


def _detail_parts(members: list[str], kind: str) -> list[str]:
    return [member for member in members if member.startswith("word/") and posixpath.basename(member).startswith(kind)]


def _paragraph_ids(comment) -> set[str]:
    return {value for paragraph in comment.iter("{%s}p" % W) if (value := _attribute(paragraph, "paraId"))}


def strip_word_comments(edit: PackageEdit, members: list[str]) -> None:
    """Remove our notes, replies to them and their anchors; drop comment parts left empty."""
    document = "word/document.xml"
    related = _related(edit, document, COMMENTS_RELATIONSHIP)
    if not related:
        return
    identifier, part = related[0]
    data = edit.get(part)
    if data is None:
        return
    comments = _xml(data)
    every = list(comments.iter("{%s}comment" % W))
    ours = [node for node in every if _attribute(node, "author") == REVIEW_AUTHOR]
    if not ours:
        return
    paragraph_ids = set().union(*(_paragraph_ids(node) for node in ours))
    # Replies point to their parent comment's last paragraph in commentsExtended.
    for path in _detail_parts(members, "commentsExtended"):
        if (content := edit.get(path)) is None:
            continue
        for entry in _xml(content).iter():
            if _attribute(entry, "paraIdParent") in paragraph_ids and (child := _attribute(entry, "paraId")):
                paragraph_ids.add(child)
    removed = [node for node in every if node in ours or _paragraph_ids(node) & paragraph_ids]
    removed_ids = {_attribute(node, "id") for node in removed}
    paragraph_ids |= set().union(*(_paragraph_ids(node) for node in removed))
    for node in removed:
        node.getparent().remove(node)
    edit.put(part, _bytes(comments))
    # Anchors live in the body, headers, footers and notes.
    for member in members:
        if not (member.startswith("word/") and member.endswith(".xml")) or member == part:
            continue
        content = edit.get(member)
        if content is None or b"comment" not in content:
            continue
        root = _xml(content)
        changed = False
        for node in list(root.iter("{%s}commentRangeStart" % W, "{%s}commentRangeEnd" % W, "{%s}commentReference" % W)):
            if _attribute(node, "id") not in removed_ids:
                continue
            parent = node.getparent()
            parent.remove(node)
            changed = True
            # A run that only carried the reference goes too.
            if _local(parent) == "r" and all(_local(child) == "rPr" for child in parent):
                parent.getparent().remove(parent)
        if changed:
            edit.put(member, _bytes(root))
    # commentsIds links paragraphs to durable ids, which key commentsExtensible.
    durable_ids = set()
    for kind in ("commentsExtended", "commentsIds", "commentsExtensible", "people"):
        for member in _detail_parts(members, kind):
            if (content := edit.get(member)) is None:
                continue
            root = _xml(content)
            stale = [entry for entry in root if _attribute(entry, "paraId") in paragraph_ids
                     or kind == "commentsExtensible" and _attribute(entry, "durableId") in durable_ids
                     or kind == "people" and _attribute(entry, "author") == REVIEW_AUTHOR]
            durable_ids |= {value for entry in stale if (value := _attribute(entry, "durableId"))}
            for entry in stale:
                root.remove(entry)
            if stale:
                edit.put(member, _bytes(root))
    if not any(True for _ in comments.iter("{%s}comment" % W)):
        _drop_part(edit, document, identifier, part)
        # The detail parts are meaningless without comments; drop them when empty.
        root = _relationships(edit, document)
        for node in list(root):
            target = _target(document, node.get("Target", ""))
            name = posixpath.basename(target)
            if any(name.startswith(kind) for kind in WORD_COMMENT_PARTS):
                content = edit.get(target)
                if content is None or not len(_xml(content)):
                    _drop_part(edit, document, node.get("Id"), target)


# ---- Excel ----

_VML_START = ('<xml xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office" '
              'xmlns:x="urn:schemas-microsoft-com:office:excel">'
              '<o:shapelayout v:ext="edit"><o:idmap v:ext="edit" data="{number}"/></o:shapelayout>'
              '<v:shapetype id="_x0000_t202" coordsize="21600,21600" o:spt="202" path="m,l,21600r21600,l21600,xe">'
              '<v:stroke joinstyle="miter"/><v:path gradientshapeok="t" o:connecttype="rect"/></v:shapetype>')
_VML_SHAPE = ('<v:shape id="_x0000_s{shape}" type="#_x0000_t202" style="position:absolute;margin-left:80pt;'
              'margin-top:2pt;width:180pt;height:70pt;z-index:{z};visibility:hidden" fillcolor="#ffffe1" o:insetmode="auto">'
              '<v:fill color2="#ffffe1"/><v:shadow on="t" color="black" obscured="t"/><v:path o:connecttype="none"/>'
              '<v:textbox style="mso-direction-alt:auto"><div style="text-align:left"></div></v:textbox>'
              '<x:ClientData ObjectType="Note"><x:MoveWithCells/><x:SizeWithCells/>'
              '<x:Anchor>{left}, 15, {top}, 2, {right}, 15, {bottom}, 4</x:Anchor><x:AutoFill>False</x:AutoFill>'
              '<x:Row>{row}</x:Row><x:Column>{column}</x:Column></x:ClientData></v:shape>')
# Worksheet children that must follow <legacyDrawing> (ECMA-376 order).
_AFTER_LEGACY_DRAWING = {"legacyDrawingHF", "drawingHF", "picture", "oleObjects", "controls",
                         "webPublishItems", "tableParts", "extLst"}


def _cell_position(reference: str) -> tuple[int, int]:
    letters = re.match(r"[A-Z]+", reference).group(0)
    column = 0
    for letter in letters:
        column = column * 26 + ord(letter) - 64
    return int(reference[len(letters):]) - 1, column - 1


def add_sheet_comments(edit: PackageEdit, sheet: str, notes: dict[str, str], members: list[str]) -> bool:
    """Attach legacy cell notes to one worksheet part. False when the sheet already has
    a legacy drawing (existing notes or form controls) that we must not touch."""
    notes = {reference: text for reference, raw in notes.items() if (text := clean_note(raw))}
    if not notes:
        return True
    root = _xml(edit.get(sheet))
    if any(_local(child) == "legacyDrawing" for child in root):
        return False
    taken = set(members) | set(edit.parts)
    number = next(index for index in range(1, 10000)
                  if f"xl/comments{index}.xml" not in taken and f"xl/drawings/vmlDrawing{index}.vml" not in taken)
    comments_part, vml_part = f"xl/comments{number}.xml", f"xl/drawings/vmlDrawing{number}.vml"
    comments = etree.Element("{%s}comments" % S, nsmap={None: S})
    etree.SubElement(etree.SubElement(comments, "{%s}authors" % S), "{%s}author" % S).text = REVIEW_AUTHOR
    comment_list = etree.SubElement(comments, "{%s}commentList" % S)
    shapes = []
    for offset, (reference, text) in enumerate(sorted(notes.items(), key=lambda item: _cell_position(item[0]))):
        comment = etree.SubElement(comment_list, "{%s}comment" % S, ref=reference, authorId="0")
        run = etree.SubElement(etree.SubElement(comment, "{%s}text" % S), "{%s}r" % S)
        words = etree.SubElement(run, "{%s}t" % S)
        words.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        words.text = text
        row, column = _cell_position(reference)
        shapes.append(_VML_SHAPE.format(shape=number * 1024 + offset + 1, z=offset + 1, row=row, column=column,
                                        left=column + 1, right=column + 4, top=max(row - 1, 0), bottom=row + 4))
    edit.put(comments_part, _bytes(comments))
    edit.put(vml_part, (_VML_START.format(number=number) + "".join(shapes) + "</xml>").encode())
    _add_relationship(edit, sheet, COMMENTS_RELATIONSHIP, comments_part)
    drawing_id = _add_relationship(edit, sheet, VML_RELATIONSHIP, vml_part)
    _set_override(edit, comments_part, SHEET_COMMENTS_TYPE)
    _ensure_default(edit, "vml", VML_TYPE)
    drawing = etree.Element("{%s}legacyDrawing" % S)
    drawing.set("{%s}id" % R, drawing_id)
    following = next((child for child in root if _local(child) in _AFTER_LEGACY_DRAWING), None)
    if following is None:
        root.append(drawing)
    else:
        following.addprevious(drawing)
    edit.put(sheet, _bytes(root))
    return True


def _without_note_shapes(vml: bytes, cells: set[tuple[int, int]]) -> tuple[bytes, int]:
    """Drop the note boxes of removed comments; return the drawing and its remaining shapes.

    Excel drawings are often not well-formed XML, so shapes are cut out as text."""
    text = vml.decode("utf-8", errors="replace")
    remaining = 0
    pieces = []
    position = 0
    for match in re.finditer(r"<v:shape\b.*?</v:shape>", text, flags=re.S):
        row = re.search(r"<x:Row>\s*(\d+)\s*</x:Row>", match.group(0))
        column = re.search(r"<x:Column>\s*(\d+)\s*</x:Column>", match.group(0))
        note = 'ObjectType="Note"' in match.group(0)
        if note and row and column and (int(row.group(1)), int(column.group(1))) in cells:
            pieces.append(text[position:match.start()])
            position = match.end()
        else:
            remaining += 1
    pieces.append(text[position:])
    return "".join(pieces).encode(), remaining


def _strip_people(edit: PackageEdit) -> set[str]:
    """Remove our entry from the workbook's person list; return the ids it had."""
    ours = set()
    for identifier, part in _related(edit, "xl/workbook.xml", PERSON_RELATIONSHIP):
        if (content := edit.get(part)) is None:
            continue
        root = _xml(content)
        mine = [node for node in root if _attribute(node, "displayName") == REVIEW_AUTHOR]
        if not mine:
            continue
        ours |= {_attribute(node, "id") for node in mine}
        for node in mine:
            root.remove(node)
        if len(root):
            edit.put(part, _bytes(root))
        else:
            _drop_part(edit, "xl/workbook.xml", identifier, part)
    return ours


def _strip_threads(edit: PackageEdit, sheet: str, people: set[str]) -> set[str]:
    """Remove our threaded comments and replies to them from one sheet; return their ids."""
    removed_ids = set()
    for identifier, part in _related(edit, sheet, THREAD_RELATIONSHIP):
        if (content := edit.get(part)) is None:
            continue
        root = _xml(content)
        threads = [node for node in root if _local(node) == "threadedComment"]
        removed = [node for node in threads if _attribute(node, "personId") in people]
        removed_ids |= {_attribute(node, "id") for node in removed}
        # Replies point to the comment they answer.
        removed += [node for node in threads if node not in removed and _attribute(node, "parentId") in removed_ids]
        removed_ids |= {_attribute(node, "id") for node in removed}
        if not removed:
            continue
        for node in removed:
            root.remove(node)
        if any(_local(node) == "threadedComment" for node in root):
            edit.put(part, _bytes(root))
        else:
            _drop_part(edit, sheet, identifier, part)
    return removed_ids


def strip_sheet_comments(edit: PackageEdit, members: list[str]) -> None:
    """Remove our cell notes (plain or threaded, with replies) from every worksheet."""
    people = _strip_people(edit)
    sheets = [member for member in members if re.fullmatch(r"xl/worksheets/[^/]+\.xml", member)]
    for sheet in sheets:
        threads = _strip_threads(edit, sheet, people)
        # A threaded comment keeps a plain copy whose author is "tc={thread id}".
        legacy_authors = {REVIEW_AUTHOR} | {"tc=" + thread for thread in threads}
        for identifier, part in _related(edit, sheet, COMMENTS_RELATIONSHIP):
            if (content := edit.get(part)) is None:
                continue
            root = _xml(content)
            authors = [node.text or "" for node in root.iter("{%s}author" % S)]
            ours = {str(index) for index, name in enumerate(authors) if name in legacy_authors}
            if not ours:
                continue
            removed = [node for node in root.iter("{%s}comment" % S) if node.get("authorId") in ours]
            if not removed:
                continue
            cells = {_cell_position(node.get("ref", "A1")) for node in removed}
            for node in removed:
                node.getparent().remove(node)
            if any(True for _ in root.iter("{%s}comment" % S)):
                edit.put(part, _bytes(root))
            else:
                _drop_part(edit, sheet, identifier, part)
            for drawing_id, vml in _related(edit, sheet, VML_RELATIONSHIP):
                if (data := edit.get(vml)) is None:
                    continue
                kept, remaining = _without_note_shapes(data, cells)
                if remaining:
                    edit.put(vml, kept)
                    continue
                _drop_part(edit, sheet, drawing_id, vml)
                worksheet = _xml(edit.get(sheet))
                for child in list(worksheet):
                    if _local(child) == "legacyDrawing" and _attribute(child, "id") == drawing_id:
                        worksheet.remove(child)
                edit.put(sheet, _bytes(worksheet))
