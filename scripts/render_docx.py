"""Render a DOCX file to page PNGs for repeatable visual verification.

This is a development helper, not part of questionnaire ingestion. LibreOffice
creates a temporary PDF, and pdf2image/Poppler converts that PDF into one PNG
per page. Temporary conversion files are deleted automatically.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from pdf2image import convert_from_path

SUPPORTED_SUFFIXES = {".docx", ".docm", ".dotx", ".dotm"}


def find_libreoffice() -> Path:
    """Return the available LibreOffice command, including the macOS app path."""
    command = shutil.which("soffice")
    if command:
        return Path(command)

    macos_command = Path(
        "/Applications/LibreOffice.app/Contents/MacOS/soffice"
    )
    if macos_command.is_file():
        return macos_command

    raise RuntimeError(
        "LibreOffice was not found. Install it or make 'soffice' available "
        "on PATH."
    )


def prepare_output_directory(output_directory: Path, overwrite: bool) -> None:
    """Create a dedicated output folder and prevent accidental overwrites."""
    output_directory.mkdir(parents=True, exist_ok=True)
    existing_pages = sorted(output_directory.glob("page-*.png"))
    if existing_pages and not overwrite:
        raise FileExistsError(
            f"Rendered pages already exist in {output_directory}. "
            "Use --overwrite to replace them."
        )
    if overwrite:
        for page_path in existing_pages:
            page_path.unlink()


def libreoffice_environment(profile_directory: Path) -> dict[str, str]:
    """Give headless LibreOffice isolated, writable configuration folders."""
    environment = os.environ.copy()
    environment["HOME"] = str(profile_directory)
    environment["XDG_CONFIG_HOME"] = str(profile_directory / "config")
    environment["XDG_CACHE_HOME"] = str(profile_directory / "cache")
    (profile_directory / "config").mkdir(exist_ok=True)
    (profile_directory / "cache").mkdir(exist_ok=True)

    if sys.platform == "darwin" and Path("/private/tmp").is_dir():
        environment["TMPDIR"] = "/private/tmp"
        environment["TEMP"] = "/private/tmp"
        environment["TMP"] = "/private/tmp"

    return environment


def convert_docx_to_pdf(
        input_path: Path,
        conversion_directory: Path,
        profile_directory: Path,
        *,
        verbose: bool = False,
) -> Path:
    """Convert a Word document directly, or through ODT when needed."""
    libreoffice = find_libreoffice()
    profile_argument = (
        f"-env:UserInstallation={profile_directory.resolve().as_uri()}"
    )
    environment = libreoffice_environment(profile_directory)
    diagnostics: list[str] = []

    def convert(source_path: Path, output_format: str) -> Path | None:
        command = [
            str(libreoffice),
            profile_argument,
            "--invisible",
            "--headless",
            "--norestore",
            "--convert-to",
            output_format,
            "--outdir",
            str(conversion_directory),
            str(source_path),
        ]
        completed = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            env=environment,
        )
        details = "\n".join(
            part.strip()
            for part in (completed.stdout, completed.stderr)
            if part.strip()
        )
        diagnostics.append(
            f"{source_path.suffix}->{output_format}: exit "
            f"{completed.returncode}; {details or 'no diagnostic output'}"
        )
        if verbose:
            print(f"[render_docx] {' '.join(command)}")
            if details:
                print(details)

        expected_path = conversion_directory / (
            f"{source_path.stem}.{output_format}"
        )
        if expected_path.is_file() and expected_path.stat().st_size > 0:
            return expected_path
        return None

    direct_pdf = convert(input_path, "pdf")
    if direct_pdf is not None:
        return direct_pdf

    intermediate_odt = convert(input_path, "odt")
    if intermediate_odt is not None:
        fallback_pdf = convert(intermediate_odt, "pdf")
        if fallback_pdf is not None:
            return fallback_pdf

    raise RuntimeError(
        "LibreOffice could not convert the document to PDF. "
        + " | ".join(diagnostics)
    )


def render_docx(
        input_path: Path,
        output_directory: Path,
        *,
        dpi: int = 150,
        emit_pdf: bool = False,
        overwrite: bool = False,
        verbose: bool = False,
) -> list[Path]:
    """Render a Word document and return the generated page-image paths."""
    input_path = input_path.expanduser().resolve()
    output_directory = output_directory.expanduser().resolve()

    if input_path.suffix.lower() not in SUPPORTED_SUFFIXES:
        raise ValueError("Input must be a DOCX, DOCM, DOTX, or DOTM file.")
    if not input_path.is_file():
        raise FileNotFoundError(f"Input document not found: {input_path}")
    if dpi <= 0:
        raise ValueError("DPI must be greater than zero.")

    prepare_output_directory(output_directory, overwrite)
    emitted_pdf_path = output_directory / f"{input_path.stem}.pdf"
    if emit_pdf and emitted_pdf_path.exists() and not overwrite:
        raise FileExistsError(
            f"Rendered PDF already exists: {emitted_pdf_path}. "
            "Use --overwrite to replace it."
        )

    temporary_base = (
        Path("/private/tmp")
        if sys.platform == "darwin" and Path("/private/tmp").is_dir()
        else None
    )
    with tempfile.TemporaryDirectory(
            prefix="limbua-libreoffice-profile-",
            dir=temporary_base,
    ) as profile_name, tempfile.TemporaryDirectory(
        prefix="limbua-docx-render-",
        dir=temporary_base,
    ) as conversion_name:
        temporary_pdf = convert_docx_to_pdf(
            input_path,
            Path(conversion_name),
            Path(profile_name),
            verbose=verbose,
        )
        pages = convert_from_path(temporary_pdf, dpi=dpi, fmt="png")
        if emit_pdf:
            shutil.copy2(temporary_pdf, emitted_pdf_path)

    page_paths: list[Path] = []
    for page_number, page in enumerate(pages, start=1):
        page_path = output_directory / f"page-{page_number}.png"
        page.save(page_path, format="PNG")
        page_paths.append(page_path)
    return page_paths


def build_argument_parser() -> argparse.ArgumentParser:
    """Build the small command-line interface for the rendering helper."""
    parser = argparse.ArgumentParser(
        description="Render a Word document to one PNG image per page."
    )
    parser.add_argument("input_path", type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--dpi", default=150, type=int)
    parser.add_argument("--emit-pdf", action="store_true")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    return parser


def main() -> None:
    """Render the requested document and print a compact completion summary."""
    args = build_argument_parser().parse_args()
    try:
        page_paths = render_docx(
            args.input_path,
            args.output_dir,
            dpi=args.dpi,
            emit_pdf=args.emit_pdf,
            overwrite=args.overwrite,
            verbose=args.verbose,
        )
    except (FileExistsError, FileNotFoundError, RuntimeError, ValueError) as error:
        raise SystemExit(f"Error: {error}") from error

    print(f"Rendered {len(page_paths)} page(s) to {args.output_dir.resolve()}")


if __name__ == "__main__":
    main()
