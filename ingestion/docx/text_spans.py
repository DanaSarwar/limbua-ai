"""Visible text positions across formatting runs, shared by inventory and writing.

Runs do not introduce spaces: Word can split both a word and a marker across
them. Actual paragraphs, tabs and breaks do. Only ordinary text may be replaced;
field codes, hyperlinks, drawings and content controls keep their own editors.
"""

import re

from docx.oxml.ns import qn


TEXT = qn("w:t")
SEPARATORS = {qn(f"w:{tag}") for tag in ("p", "tab", "br", "cr")}
OMITTED = {qn(f"w:{tag}") for tag in ("tbl", "drawing", "pict", "object", "txbxContent")}
PROTECTED = OMITTED | {qn(f"w:{tag}") for tag in ("sdt", "hyperlink", "fldSimple", "fldChar", "instrText")}
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"


def visible_text_map(element):
    """Return normalized text and each character's original text-node position."""
    raw = []
    def visit(node):
        if node.tag in OMITTED:
            return
        if node.tag in SEPARATORS:
            raw.append((" ", None))
        elif node.tag == TEXT:
            raw.extend((character, (node, index)) for index, character in enumerate(node.text or ""))
        for child in node:
            visit(child)
    visit(element)
    characters = []
    locations = []
    pending_space = None
    for character, location in raw:
        if character.isspace():
            if characters and pending_space is None:
                pending_space = (" ", location)
            continue
        if pending_space is not None:
            characters.append(" ")
            locations.append(pending_space[1])
            pending_space = None
        characters.append(character)
        locations.append(location)
    return "".join(characters), locations


def _ordinary_text(node, container):
    if node is None:
        return False
    for parent in node.iterancestors():
        if parent is container:
            return True
        if parent.tag in PROTECTED:
            return False
    return False


def span_is_writable(container, start, end, expected):
    # Generated field results can be replaced by Word on reopen. They are not
    # stable blanks, even when their cached text happens to contain underscores.
    if any(node.tag in {qn("w:fldChar"), qn("w:instrText"), qn("w:fldSimple")} for node in container.iter()):
        return False
    text, positions = visible_text_map(container)
    if not 0 <= start <= end <= len(text) or text[start:end] != expected:
        return False
    # A zero-width slot after a label belongs to the preceding text node. In
    # particular, a following tab is a separator, not a writable character.
    selected = (positions[start:end] if start != end else
                positions[start - 1:start] if start else positions[:1])
    return bool(selected) and all(position is not None and _ordinary_text(position[0], container)
                                  for position in selected)


def replace_text_span(container, start, end, expected, value):
    """Replace only this range, retaining run properties and surrounding text.

    Apply several edits in one container from right to left. The caller first
    validates the whole group, so an existing mark never gets cleared halfway.
    """
    if not span_is_writable(container, start, end, expected):
        return False
    if "\n" in value or "\r" in value:
        return False
    _, positions = visible_text_map(container)
    if start == end and start:
        first_node, first_offset = positions[start - 1]
        first_offset += 1
    else:
        first_node, first_offset = positions[start]
    if start == end:
        first_node.text = (first_node.text or "")[:first_offset] + value + (first_node.text or "")[first_offset:]
        first_node.set(XML_SPACE, "preserve")
        return True
    by_node = {}
    for node, offset in positions[start:end]:
        by_node.setdefault(node, []).append(offset)
    for node, offsets in by_node.items():
        text = node.text or ""
        insertion = value if node is first_node else ""
        node.text = text[:min(offsets)] + insertion + text[max(offsets) + 1:]
        node.set(XML_SPACE, "preserve")
    return True


def choice_label(value):
    cleaned = " ".join(value.strip("☐☒☑□ \t\n").casefold().split())
    # Normalize only trailing footnote marks on an otherwise exact caption.
    # Original text and its footnote stay in the native inventory/model view.
    cleaned = re.sub(r"\s*[*†‡¹²³⁴⁵⁶⁷⁸⁹⁰]+$", "", cleaned).rstrip()
    if cleaned in {"yes", "ja", "yes / ja", "ja / yes"}:
        return "Yes"
    if cleaned in {"no", "nein", "no / nein", "nein / no"}:
        return "No"
    if cleaned in {"n/a", "na", "n.a.", "not applicable", "nicht zutreffend", "nicht anwendbar"}:
        return "N/A"
    # Bilingual captions such as "Oui / Yes" or "Non/ No": every part must say the same.
    parts = [part.strip() for part in cleaned.split("/")]
    if len(parts) == 2 and all(parts):
        words = {"yes": {"yes", "ja", "oui", "sí", "si", "sì"}, "no": {"no", "nein", "non"}}
        for meaning, label in (("yes", "Yes"), ("no", "No")):
            if all(part in words[meaning] for part in parts):
                return label
    return None


SQUARE = re.compile(r"[☐□☒☑]")
# A caption that ends the text before the first box ("... ready to eat Yes ☐").
TRAILING_CHOICE_WORD = re.compile(
    r"(?:yes|no|ja|nein|n/?a|not\s+applicable|nicht\s+(?:zutreffend|anwendbar))\s*$", re.IGNORECASE)
SHORT_CAPTION = 40


def boxes_follow_captions(text):
    """Return one caption per box when every box comes AFTER its caption, else None.

    "Yes ☐ No ☐ N/A ☐" and "Is it ready to eat Yes ☐ No ☐?" put the caption first.
    Reading them box-then-caption would give the box after "Yes" the label "No",
    and ticking "No" would tick Yes's box. The layout is recognised only when the
    text starts with a caption, every gap between boxes holds a caption and nothing
    but punctuation follows the last box. Anything else keeps box-then-caption.
    """
    markers = list(SQUARE.finditer(text))
    if not markers:
        return None
    before = text[:markers[0].start()].strip(" \t|,;/")
    after = text[markers[-1].end():].strip(" \t?.:;)")
    gaps = [text[left.end():right.start()].strip(" \t|,;/") for left, right in zip(markers, markers[1:])]
    if not before or after or not all(gaps):
        return None
    word = TRAILING_CHOICE_WORD.search(before)
    if word:
        first = word.group()
    elif len(before) <= SHORT_CAPTION and not re.search(r"[?:]", before):
        first = before
    else:
        return None          # a long question before the first box names no option
    return [first, *gaps]


def square_choices(text):
    """Index visible square glyphs and their labels, without grouping them.

    The caller supplies one paragraph/tab/break segment. Usually a label follows
    its box ("☐ Yes ☐ No") and ends at the next square or that real boundary;
    formatting runs never end a label. When every box follows its caption
    ("Yes ☐ No ☐"), each box takes the caption before it instead.
    Bare squares keep no label so the model can cite an observed column heading.
    """
    markers = list(SQUARE.finditer(text))
    captions = boxes_follow_captions(text)
    for index, marker in enumerate(markers):
        if captions is not None:
            label = captions[index]
        else:
            end = markers[index + 1].start() if index + 1 < len(markers) else len(text)
            label = text[marker.end():end].strip(" \t|,;/")
        yield choice_label(label) or label or None, marker.start(), marker.end(), marker.group()


def parenthesized_choices(text):
    """Describe observed markers with their labels, without a choice vocabulary."""
    cursor = 0
    for match in re.finditer(r"\(\s*(?P<mark>[Xx✓✔]?)\s*\)", text):
        prefix = text[cursor:match.start()].strip(" |,;/")
        label = re.split(r"[:?]", prefix)[-1].strip()
        cursor = match.end()
        if not label or len(label) > 240:
            continue
        start, end = match.span("mark")
        yield choice_label(label) or label, start, end, text[start:end]
