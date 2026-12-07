"""Old Word text form fields (FORMTEXT), shared by the reader and the writer.

Older forms put grey input boxes into the text with Word's legacy form fields.
In the XML one field is a sequence of runs inside one paragraph:

    begin (with <w:ffData><w:textInput/>)  ->  field code " FORMTEXT "
    -> separate  ->  result runs (what Word shows, usually 5 en spaces)  ->  end

Only the result runs hold the visible answer. Writing an answer replaces their
text and leaves the field itself (and its code) intact, so Word still shows an
input box that the customer can edit.
"""

from dataclasses import dataclass, field

from docx.oxml.ns import qn


FIELD_CHAR = qn("w:fldChar")
FIELD_TYPE = qn("w:fldCharType")
RUN = qn("w:r")
TEXT = qn("w:t")
SEPARATORS = frozenset({qn("w:tab"), qn("w:br"), qn("w:cr")})


@dataclass
class FormTextField:
    begin: object = field(repr=False)            # the <w:fldChar w:fldCharType="begin"> element
    result_runs: list = field(default_factory=list, repr=False)
    complete: bool = False                       # begin, separate and end all in this paragraph
    has_result: bool = False                     # a separate mark was seen

    @property
    def properties(self):
        return self.begin.find(qn("w:ffData"))

    @property
    def text(self) -> str:
        return "".join(node.text or "" for run in self.result_runs for node in run.iter(TEXT))

    @property
    def is_blank(self) -> bool:
        return not self.text.strip()   # en spaces and no-break spaces count as blank

    @property
    def max_length(self) -> int | None:
        limit = self.properties.find(f"{qn('w:textInput')}/{qn('w:maxLength')}")
        value = limit.get(qn("w:val")) if limit is not None else None
        return int(value) if value and value.isdigit() and int(value) > 0 else None

    @property
    def writable(self) -> bool:
        """A plain, enabled text box whose result can be replaced in place."""
        kind = self.properties.find(f"{qn('w:textInput')}/{qn('w:type')}")
        enabled = self.properties.find(qn("w:enabled"))
        return (self.complete and bool(self.result_runs)
                and (kind is None or kind.get(qn("w:val"), "regular") == "regular")
                and (enabled is None or enabled.get(qn("w:val"), "1") not in {"0", "false", "off"}))


def form_text_fields(paragraph) -> list[FormTextField]:
    """Every FORMTEXT field that starts in this paragraph, in document order."""
    fields, open_fields = [], []
    for run in paragraph.iter(RUN):
        mark = run.find(FIELD_CHAR)
        if mark is not None:
            kind = mark.get(FIELD_TYPE)
            if kind == "begin":
                current = FormTextField(mark)
                open_fields.append(current)
                properties = mark.find(qn("w:ffData"))
                if properties is not None and properties.find(qn("w:textInput")) is not None:
                    fields.append(current)
            elif kind == "separate" and open_fields:
                open_fields[-1].has_result = True
            elif kind == "end" and open_fields:
                open_fields.pop().complete = True
            continue
        # Only text directly in the innermost open field's result belongs to it.
        if open_fields and open_fields[-1].has_result and run.find(TEXT) is not None:
            open_fields[-1].result_runs.append(run)
    return fields


def text_offset_before(paragraph, field: FormTextField) -> int:
    """Position of the field in the paragraph's normalized visible text."""
    parts = []
    for node in paragraph.iter():
        if node is field.begin:
            break
        if node.tag in SEPARATORS:
            parts.append(" ")
        elif node.tag == TEXT and node.text:
            parts.append(node.text)
    return len(" ".join("".join(parts).split()))


def write_form_text(field: FormTextField, value: str) -> bool:
    """Replace a blank field's placeholder result with ``value``; never other text."""
    if not field.writable or not field.is_blank or "\n" in value or "\r" in value:
        return False
    if field.max_length is not None and len(value) > field.max_length:
        return False   # Word would cut the answer; it stays for manual review
    first, *rest = field.result_runs
    texts = list(first.iter(TEXT))
    texts[0].text = value
    texts[0].set(qn("xml:space"), "preserve")
    for extra in texts[1:]:
        extra.getparent().remove(extra)
    for run in rest:
        run.getparent().remove(run)
    return True
