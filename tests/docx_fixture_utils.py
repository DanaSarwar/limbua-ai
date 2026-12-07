"""Small helpers for creating DOCX package variants in temporary tests."""

from pathlib import Path
from zipfile import ZipFile


TEMPLATE_MAIN_CONTENT_TYPE = (
    b"application/vnd.openxmlformats-officedocument."
    b"wordprocessingml.template.main+xml"
)
DOCUMENT_MAIN_CONTENT_TYPE = (
    b"application/vnd.openxmlformats-officedocument."
    b"wordprocessingml.document.main+xml"
)


def mark_docx_package_as_template(path: Path) -> None:
    """Change a temporary DOCX fixture to the internal type used by DOTX."""
    with ZipFile(path) as source_package:
        entries = [
            (entry, source_package.read(entry.filename))
            for entry in source_package.infolist()
        ]
        package_comment = source_package.comment

    with ZipFile(path, mode="w") as template_package:
        template_package.comment = package_comment
        for entry, entry_content in entries:
            if entry.filename == "[Content_Types].xml":
                entry_content = entry_content.replace(
                    DOCUMENT_MAIN_CONTENT_TYPE,
                    TEMPLATE_MAIN_CONTENT_TYPE,
                )
            template_package.writestr(entry, entry_content)
