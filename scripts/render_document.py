"""Render a DOCX, XLSX, or PDF to local page PNGs for visual QA.

This development helper deliberately stays outside questionnaire ingestion.
It uses LibreOffice only for office documents, then converts the resulting PDF
to PNG files.  Keeping the renderer local makes visual QA repeatable without
loading each page into an AI conversation.
"""

from __future__ import annotations

import argparse
import shutil
import tempfile
from pathlib import Path

from pdf2image import convert_from_path

try:  # Support both package imports in tests and direct script execution.
    from scripts.render_docx import convert_docx_to_pdf, prepare_output_directory
except ModuleNotFoundError:  # pragma: no cover - exercised by the CLI command.
    from render_docx import convert_docx_to_pdf, prepare_output_directory


OFFICE_SUFFIXES = {".docx", ".docm", ".dotx", ".dotm", ".xlsx", ".xlsm", ".xls"}
SUPPORTED_SUFFIXES = OFFICE_SUFFIXES | {".pdf"}


def render_document(
        input_path: Path,
        output_directory: Path,
        *,
        dpi: int = 150,
        emit_pdf: bool = False,
        overwrite: bool = False,
        verbose: bool = False,
) -> list[Path]:
    """Render a supported office document or PDF and return page PNG paths."""
    input_path = input_path.expanduser().resolve()
    output_directory = output_directory.expanduser().resolve()
    suffix = input_path.suffix.lower()

    if suffix not in SUPPORTED_SUFFIXES:
        supported = ", ".join(sorted(SUPPORTED_SUFFIXES))
        raise ValueError(f"Unsupported input type '{suffix}'. Supported: {supported}")
    if not input_path.is_file():
        raise FileNotFoundError(f"Input document not found: {input_path}")
    if dpi <= 0:
        raise ValueError("DPI must be greater than zero.")

    prepare_output_directory(output_directory, overwrite)
    emitted_pdf_path = output_directory / f"{input_path.stem}.pdf"
    if emit_pdf and emitted_pdf_path.exists() and not overwrite:
        raise FileExistsError(
            f"Rendered PDF already exists: {emitted_pdf_path}. Use --overwrite."
        )

    if suffix == ".pdf":
        pdf_path = input_path
        if emit_pdf:
            shutil.copy2(pdf_path, emitted_pdf_path)
    else:
        with tempfile.TemporaryDirectory(
                prefix="limbua-render-",
                dir="/private/tmp" if Path("/private/tmp").is_dir() else None,
        ) as temporary_directory:
            temporary_path = Path(temporary_directory)
            profile_directory = temporary_path / "profile"
            profile_directory.mkdir()
            pdf_path = convert_docx_to_pdf(
                input_path,
                temporary_path,
                profile_directory,
                verbose=verbose,
            )
            if emit_pdf:
                shutil.copy2(pdf_path, emitted_pdf_path)
            pages = convert_from_path(pdf_path, dpi=dpi, fmt="png")
            return _save_pages(pages, output_directory)

    return _save_pages(convert_from_path(pdf_path, dpi=dpi, fmt="png"), output_directory)


def _save_pages(pages: list[object], output_directory: Path) -> list[Path]:
    """Write rendered Pillow images using stable, sortable names."""
    page_paths: list[Path] = []
    for page_number, page in enumerate(pages, start=1):
        page_path = output_directory / f"page-{page_number}.png"
        page.save(page_path, format="PNG")
        page_paths.append(page_path)
    return page_paths


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Render a DOCX, XLSX, or PDF to local page PNGs."
    )
    parser.add_argument("input_path", type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--dpi", default=150, type=int)
    parser.add_argument("--emit-pdf", action="store_true")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    try:
        pages = render_document(
            args.input_path,
            args.output_dir,
            dpi=args.dpi,
            emit_pdf=args.emit_pdf,
            overwrite=args.overwrite,
            verbose=args.verbose,
        )
    except (FileExistsError, FileNotFoundError, RuntimeError, ValueError) as error:
        raise SystemExit(f"Error: {error}") from error

    print(f"Rendered {len(pages)} page(s) to {args.output_dir.resolve()}")


if __name__ == "__main__":
    main()
