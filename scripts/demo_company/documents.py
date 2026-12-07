"""Write the invented source documents as PDF files, each marked as fictional.

They are plain data sheets, not imitations of real certificates: no logos, seals or
signatures. Word files are built first and LibreOffice turns them into PDF.
"""

from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from docx import Document as new_document
from docx.shared import Pt, RGBColor

from scripts.demo_company.facts import FACT_GROUPS
from scripts.demo_company.meanings import fact_labels
from scripts.demo_company.records import CERTIFICATES, Document, all_documents, subject_name
from scripts.demo_company.values import shown

NOTICE = "FICTIONAL DEMO - invented company, not a real document"


def _table(document, rows: list[tuple[str, str]]) -> None:
    table = document.add_table(rows=0, cols=2, style="Table Grid")
    for label, value in rows:
        cells = table.add_row().cells
        cells[0].text, cells[1].text = label, value


def _certificate_rows(certificate) -> list[tuple[str, str]]:
    rows = [("Standard", certificate.scheme.upper().replace("_", " ")),
            ("Company or site", subject_name(certificate.kind, certificate.holder)),
            ("Certified", shown(certificate.held))]
    if certificate.issuer:
        rows.append(("Issued by", certificate.issuer))
    if certificate.valid_until:
        rows.append(("Valid", f"{certificate.valid_from} to {certificate.valid_until}"))
    if certificate.products:
        rows.append(("Products", ", ".join(subject_name("product", item) for item in certificate.products)))
    return rows


def _word_file(identifier: str, source: Document, labels: dict[str, str]):
    document = new_document()
    document.core_properties.author = "Fictional demo"
    document.core_properties.comments = NOTICE
    notice = document.sections[0].header.paragraphs[0].add_run(NOTICE)
    notice.bold, notice.font.size, notice.font.color.rgb = True, Pt(12), RGBColor(0xC0, 0x00, 0x00)
    document.add_heading(source.title, level=1)
    document.add_paragraph(f"Issued on {source.issued_on}")
    for group in (item for item in FACT_GROUPS if item.source == identifier):
        document.add_heading(subject_name(group.kind, group.subject), level=2)
        _table(document, [(labels[predicate], shown(value)) for predicate, value in group.values.items()])
    for certificate in (item for item in CERTIFICATES if item.document_id() == identifier):
        document.add_heading("Certificate status", level=2)
        _table(document, _certificate_rows(certificate))
    if identifier == "staff_directory_2025":
        document.add_paragraph("Replaced by the staff directory 2026. No answer uses this document.")
    return document


def write_documents(folder: Path) -> None:
    # Imported here because it needs a development package; reading the demo does not.
    from scripts.render_docx import find_libreoffice, libreoffice_environment
    folder.mkdir(parents=True, exist_ok=True)
    labels = fact_labels()
    with TemporaryDirectory() as temporary:
        word_files = []
        for identifier, source in all_documents().items():
            path = Path(temporary) / f"{identifier}.docx"
            _word_file(identifier, source, labels).save(path)
            word_files.append(str(path))
        profile = Path(temporary) / "profile"
        profile.mkdir()
        subprocess.run([str(find_libreoffice()), "--headless", "--convert-to", "pdf", "--outdir", str(folder), *word_files],
                       check=True, capture_output=True, env=libreoffice_environment(profile), timeout=300)
