"""Read native structure independently of the legacy question detector."""

from hashlib import sha256
from pathlib import Path

from models.interpretation import DocumentInventory


MAX_INVENTORY_ITEMS = 20000


def inventory_document(input_path: str | Path) -> DocumentInventory:
    """Return private local structure without loading knowledge or matching.

    No file is saved. A before/after digest prevents returning a map of a source
    that changed while it was read. Unsupported regions are stated explicitly.
"""
    path = Path(input_path).resolve()
    if not path.is_file():
        raise FileNotFoundError("Questionnaire input was not found.")
    suffix = path.suffix.lower()
    if suffix not in {".docx", ".xlsx"}:
        raise ValueError("Native inventory supports DOCX and XLSX only.")
    digest = sha256(path.read_bytes()).hexdigest()
    if suffix == ".docx":
        from ingestion.docx.inventory import inventory_docx
        inventory = inventory_docx(path, digest)
    else:
        from ingestion.xlsx.inventory import inventory_xlsx
        inventory = inventory_xlsx(path, digest)
    if len(inventory.sources) + len(inventory.targets) > MAX_INVENTORY_ITEMS:
        raise ValueError("Questionnaire structure exceeds the inventory limit.")
    if sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError("Input changed during native inventory; read it again.")
    return inventory
