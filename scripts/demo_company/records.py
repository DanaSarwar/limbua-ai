"""The demo's source documents, certificates and who is responsible for what.

Current certificates run until 2035 so the public demo keeps working; a real one
is renewed every year. Issuers are invented: no real certification body may
appear to have certified a company that does not exist.
"""

from datetime import date
from typing import NamedTuple

from scripts.demo_company.catalog import ENTITIES, PEOPLE, PRODUCTS, SITES

VERIFIED_ON = date(2026, 12, 1)
CURRENT_UNTIL = date(2035, 12, 31)


class Document(NamedTuple):
    """One invented source document (``demo/data/evidence/<id>.pdf``)."""
    title: str
    kind: str
    issued_on: date = date(2026, 11, 2)
    valid_until: date | None = None
    confidentiality: str = "internal"
    supersedes: tuple[str, ...] = ()


DOCUMENTS = {
    "company_profile": Document("Company profile", "company_record"),
    "staff_directory_2025": Document("Staff directory 2025", "company_record", date(2025, 1, 15)),
    "staff_directory_2026": Document("Staff directory 2026", "company_record", supersedes=("staff_directory_2025",)),
    "warehouse_sheet": Document("Musterlager warehouse sheet", "company_record"),
    "bank_details": Document("Bank details", "company_record", confidentiality="restricted"),
    "quality_manual_colombia": Document("Quality manual Colombia", "process_document"),
    "quality_manual_peru": Document("Quality manual Peru", "process_document"),
    "code_of_conduct": Document("Code of conduct, environment and deforestation statement", "declaration"),
    "allergen_declaration": Document("Allergen declaration", "declaration"),
    "brazil_partner_declaration": Document("Supplier declaration of Fazenda Exemplo", "declaration"),
    "specification_colombia": Document("Specification Organic Green Coffee Colombia", "product_specification"),
    "specification_peru": Document("Specification Organic Green Coffee Peru", "product_specification"),
    "specification_brazil": Document("Specification Green Coffee Brazil Natural", "product_specification"),
}


class Certificate(NamedTuple):
    """One certificate status of one holder."""
    scheme: str
    kind: str                 # entity or site
    holder: str
    issuer: str | None = "Muster Cert (fictional)"
    held: bool = True
    valid_from: date | None = date(2026, 1, 1)
    valid_until: date | None = CURRENT_UNTIL
    products: tuple[str, ...] = ()
    source: str = ""          # empty: the certificate has its own document

    def document_id(self) -> str:
        return self.source or f"certificate_{self.scheme}_{self.holder}"


CERTIFICATES = [
    Certificate("eu_organic", "entity", "germany_gmbh"),
    Certificate("eu_organic", "entity", "colombia_sas"),
    Certificate("eu_organic", "entity", "peru_sac"),
    Certificate("usda_nop", "entity", "colombia_sas"),
    Certificate("fair_for_life", "entity", "colombia_sas"),
    Certificate("ifs", "entity", "colombia_sas"),
    Certificate("ifs", "site", "huila_mill"),
    Certificate("gfsi", "entity", "colombia_sas", source="certificate_ifs_colombia_sas"),
    Certificate("brc", "entity", "peru_sac"),
    Certificate("brc", "site", "cajamarca_mill"),
    Certificate("gfsi", "entity", "peru_sac", source="certificate_brc_peru_sac"),
    # Traps: only the Peruvian company holds this one, and only for the Peruvian coffee ...
    Certificate("rainforest_alliance", "entity", "peru_sac", products=("organic_peru",)),
    # ... this one has expired, so it must not be answered with Yes ...
    Certificate("naturland", "entity", "colombia_sas", valid_from=date(2024, 7, 1), valid_until=date(2025, 6, 30)),
    # ... and this "No" is stated by the company. A missing certificate alone never becomes "No".
    Certificate("iso_9001", "entity", "colombia_sas", issuer=None, held=False, valid_from=None, valid_until=None, source="company_profile"),
]


class Responsibility(NamedTuple):
    person: str
    role: str
    last_used_on: date | None = None      # of several holders, the one used last is filled first


RESPONSIBILITIES = [
    Responsibility("erika_mustermann", "management"),
    Responsibility("erika_mustermann", "accounting"),
    Responsibility("erika_mustermann", "emergency.after_hours", date(2026, 5, 4)),
    Responsibility("max_mustermann", "quality", date(2026, 10, 12)),
    Responsibility("rosa_modelo", "quality", date(2026, 3, 9)),
    Responsibility("max_mustermann", "emergency", date(2026, 10, 12)),
    Responsibility("jonas_beispiel", "emergency", date(2026, 5, 4)),
    Responsibility("max_mustermann", "emergency.after_hours", date(2026, 10, 12)),
    Responsibility("jonas_beispiel", "emergency.secondary"),
    Responsibility("lena_beispiel", "sales", date(2026, 10, 12)),
    Responsibility("sam_sample", "sales", date(2026, 2, 2)),
    Responsibility("lena_beispiel", "order"),
    Responsibility("erika_mustermann", "invoicing"),
    Responsibility("jonas_beispiel", "warehouse"),
    Responsibility("carlos_ejemplo", "manufacturing"),
    Responsibility("maria_ejemplo", "purchasing"),
]


def subject_name(kind: str, identifier: str) -> str:
    """The catalog name of one company, site, product or person."""
    if kind == "person":
        return PEOPLE[identifier][0]
    return {"entity": ENTITIES, "site": SITES, "product": PRODUCTS}[kind][identifier]["name"]


def all_documents() -> dict[str, Document]:
    """The written documents plus one for every certificate that needs its own."""
    documents = dict(DOCUMENTS)
    for certificate in CERTIFICATES:
        if not certificate.source:
            title = f"Certificate record {certificate.scheme.upper().replace('_', ' ')}: {subject_name(certificate.kind, certificate.holder)}"
            documents[certificate.document_id()] = Document(title, "certificate", certificate.valid_from, certificate.valid_until)
    return documents
