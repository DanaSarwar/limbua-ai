"""Temporary page pictures for Assisted interpretation, never a write authority.

LibreOffice renders a private native copy; Poppler produces bounded JPEG pages.
Only the active Excel sheet is rendered. Originals and print settings are never
saved back. Missing tools/limits are reported rather than hiding dropped pages.
"""

import asyncio
import base64
from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import shutil
import signal
from tempfile import TemporaryDirectory
from time import monotonic
from zipfile import ZipFile

from lxml import etree as ET

from ingestion.docx.package import CONTENT_TYPES_PART, DOCUMENT_MAIN_CONTENT_TYPE, TEMPLATE_MAIN_CONTENT_TYPE
from questionnaire.discovery_payload import check_inventory_input


MAX_IMAGE_PAGES = 32
MAX_IMAGE_BYTES = 12 * 1024 * 1024


def _binary(name):
    found = shutil.which(name)
    if found:
        return found
    # macOS GUI launchers may omit Homebrew from PATH.
    return next((str(path) for directory in ("/opt/homebrew/bin", "/usr/local/bin")
                 if (path := Path(directory) / name).is_file()), None)


@dataclass(frozen=True)
class DocumentImage:
    page_id: str
    data_url: str = field(repr=False)
    # The page's printed text, used only to find which pages show a part of a long form.
    text: str = field(default="", repr=False)


@dataclass(frozen=True)
class DocumentImages:
    pages: tuple[DocumentImage, ...] = ()
    issues: tuple[str, ...] = ()


def _render_copy(source, destination):
    """Preserve the package, normalizing renamed templates/active-sheet scope."""
    with ZipFile(source) as original, ZipFile(destination, "w") as copied:
        entries = original.infolist()
        if len(entries) > 10000 or sum(entry.file_size for entry in entries) > 250 * 1024 * 1024:
            raise ValueError("Document package exceeds rendering limits.")
        for entry in entries:
            data = original.read(entry.filename)
            if source.suffix.lower() == ".docx" and entry.filename == CONTENT_TYPES_PART:
                data = data.replace(TEMPLATE_MAIN_CONTENT_TYPE, DOCUMENT_MAIN_CONTENT_TYPE)
            if source.suffix.lower() == ".xlsx" and entry.filename == "xl/workbook.xml":
                workbook = ET.fromstring(data, parser=ET.XMLParser(resolve_entities=False, no_network=True))
                namespace = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
                view = workbook.find("s:bookViews/s:workbookView", namespace)
                active = int(view.get("activeTab", "0")) if view is not None else 0
                sheets = workbook.findall("s:sheets/s:sheet", namespace)
                if not 0 <= active < len(sheets):
                    raise ValueError("Invalid active worksheet.")
                for index, sheet in enumerate(sheets):
                    sheet.set("state", "visible" if index == active else "hidden")
                # Calc can export explicitly named print areas even on hidden
                # sheets. Keep only active-sheet print ranges in this private
                # copy, retaining every sheet/formula for cross-sheet references.
                for name in workbook.findall("s:definedNames/s:definedName", namespace):
                    if (name.get("name") in {"_xlnm.Print_Area", "_xlnm.Print_Titles"}
                            and name.get("localSheetId") not in {None, str(active)}):
                        name.getparent().remove(name)
                data = ET.tostring(workbook, encoding="utf-8", xml_declaration=True)
            copied.writestr(entry, data)


async def _command(arguments, *, environment, deadline):
    """Terminate this conversion's own process group on timeout or disconnect."""
    if monotonic() >= deadline:
        raise TimeoutError
    process = await asyncio.create_subprocess_exec(*map(str, arguments),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        env=environment, start_new_session=(os.name == "posix"))
    try:
        stdout, _ = await asyncio.wait_for(process.communicate(), max(0.01, deadline - monotonic()))
    except BaseException:
        try:
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
        except ProcessLookupError:
            pass
        await process.wait()
        raise
    if process.returncode:
        raise ValueError("Document rendering failed.")
    return stdout


async def _page_texts(text_tool, pdf, count, *, environment, deadline) -> list[str]:
    """Each page's printed text; empty texts when the tool is missing or fails (pictures still work)."""
    if not text_tool:
        return [""] * count
    try:
        output = await _command([text_tool, "-enc", "UTF-8", pdf, "-"], environment=environment, deadline=deadline)
    except (OSError, ValueError):
        return [""] * count
    pages = output.decode("utf-8", "replace").split("\f")     # one form feed after every page
    return [*pages[:count], *[""] * max(0, count - len(pages))]


async def render_document_images(inventory, *, timeout_seconds=30) -> DocumentImages:
    """Render all pages within limits; never silently return a partial document."""
    check_inventory_input(inventory)
    office = _binary("soffice")
    macos_office = Path("/Applications/LibreOffice.app/Contents/MacOS/soffice")
    office = office or (str(macos_office) if macos_office.is_file() else None)
    info, raster, text_tool = _binary("pdfinfo"), _binary("pdftoppm"), _binary("pdftotext")
    if not office or not info or not raster:
        return DocumentImages(issues=("document_images_unavailable",))
    deadline = monotonic() + timeout_seconds
    # A renderer has no reason to inherit the application's API credentials.
    environment = {key: value for key, value in os.environ.items()
                   if not key.endswith(("_API_KEY", "_TOKEN", "_SECRET"))}
    environment["LC_ALL"] = "C"
    try:
        with TemporaryDirectory(prefix="limbua-document-images-") as temporary:
            root = Path(temporary)
            source = root / ("questionnaire" + inventory.source_path.suffix.lower())
            _render_copy(inventory.source_path, source)
            profile = root / "profile"
            profile.mkdir()
            await _command([office, "-env:UserInstallation=" + profile.as_uri(), "--headless",
                "--norestore", "--convert-to", "pdf", "--outdir", root, source],
                environment=environment, deadline=deadline)
            pdf = source.with_suffix(".pdf")
            if not pdf.is_file():
                raise ValueError("No rendered document.")
            details = await _command([info, pdf], environment=environment, deadline=deadline)
            match = re.search(rb"^Pages:\s*(\d+)\s*$", details, flags=re.MULTILINE)
            if not match:
                raise ValueError("Cannot count rendered pages.")
            count = int(match.group(1))
            if not 1 <= count <= MAX_IMAGE_PAGES:
                return DocumentImages(issues=("document_images_page_limit",))
            await _command([raster, "-jpeg", "-jpegopt", "quality=82", "-scale-to", "1600",
                pdf, root / "page"], environment=environment, deadline=deadline)
            pages = sorted(root.glob("page-*.jpg"), key=lambda path: int(path.stem.rsplit("-", 1)[1]))
            if len(pages) != count:
                raise ValueError("Some rendered pages are missing.")
            if sum(page.stat().st_size for page in pages) > MAX_IMAGE_BYTES:
                return DocumentImages(issues=("document_images_size_limit",))
            texts = await _page_texts(text_tool, pdf, count, environment=environment, deadline=deadline)
            images = tuple(DocumentImage(f"P{index}", "data:image/jpeg;base64,"
                           + base64.b64encode(page.read_bytes()).decode("ascii"), text)
                           for index, (page, text) in enumerate(zip(pages, texts), 1))
    except asyncio.CancelledError:
        raise
    except TimeoutError:
        return DocumentImages(issues=("document_images_timeout",))
    except (OSError, ValueError):
        return DocumentImages(issues=("document_images_failed",))
    check_inventory_input(inventory)
    return DocumentImages(images)
