"""Who and what exists in the demo: companies, sites, products, buyers, people and setups.

Everything is invented. The company name is written once (``COMPANY``) and no ID
contains it, so renaming the demo means changing ``COMPANY`` and ``DOMAIN`` here
and running ``python -m scripts.demo_company.build`` again.
"""

COMPANY = "Wolkenbohne"
DOMAIN = "wolkenbohne.example"          # .example can never be a real website
ENTITIES = {
    "germany_gmbh": {
        "name": f"{COMPANY} GmbH", "aliases": [f"{COMPANY} Germany", f"{COMPANY} Deutschland"],
        "description": "Fictional German importer and sales company; answers European customers."},
    "colombia_sas": {
        "name": f"{COMPANY} Colombia S.A.S.", "aliases": [f"{COMPANY} Colombia"],
        "description": "Fictional Colombian parent company and organic operator; runs the Huila and Nariño dry mills."},
    "peru_sac": {
        "name": f"{COMPANY} Perú S.A.C.", "aliases": [f"{COMPANY} Peru"],
        "description": "Fictional Peruvian company running the Cajamarca dry mill; a separate legal company."},
    "usa_llc": {
        "name": f"{COMPANY} USA LLC", "aliases": [f"{COMPANY} USA"],
        "description": "Fictional US trading company; sells the South American coffees in the United States."},
    "brazil_partner": {
        "name": "Fazenda Exemplo Ltda.", "aliases": ["Fazenda Exemplo"],
        "description": "Fictional Brazilian partner farm, not part of the group; makes the Brazil natural coffee."},
}
ENTITIES = {identifier: {**entity, "entity_type": "legal_entity"} for identifier, entity in ENTITIES.items()}

SITES = {
    "germany_office": {"name": f"{COMPANY} GmbH office", "aliases": ["Musterstadt office", "Musterstraße 1"],
                       "site_type": "office", "operated_by": "germany_gmbh"},
    "huila_mill": {"name": "Huila dry mill", "aliases": ["Huila"],
                   "site_type": "production_and_warehouse", "operated_by": "colombia_sas"},
    "narino_mill": {"name": "Nariño dry mill", "aliases": ["Nariño", "Narino"],
                    "site_type": "production", "operated_by": "colombia_sas"},
    "cajamarca_mill": {"name": "Cajamarca dry mill", "aliases": ["Cajamarca"],
                       "site_type": "production_and_warehouse", "operated_by": "peru_sac"},
    "brazil_farm": {"name": "Fazenda Exemplo, Minas Gerais", "aliases": ["Minas Gerais"],
                    "site_type": "production", "operated_by": "brazil_partner", "external": True},
    "musterlager": {"name": "Musterlager warehouse", "aliases": ["Musterlager"],
                    "description": "External storage partner for the European market.",
                    "site_type": "warehouse", "external": True},
    "usa_office": {"name": f"{COMPANY} USA office", "aliases": ["Sampletown office"],
                   "site_type": "office", "operated_by": "usa_llc"},
    # Used when a form asks for "the" production location and names no mill.
    "colombia_general": {"name": "Colombia, general production location", "aliases": ["Colombia"],
                         "site_type": "general_location", "operated_by": "colombia_sas"},
}

COLOMBIAN = {"default_manufacturer": "colombia_sas", "default_site": "colombia_general",
             "approved_manufacturers": ["colombia_sas"],
             "approved_sites": ["colombia_general", "huila_mill", "narino_mill"]}
PRODUCTS = {
    "organic_colombia": {
        "name": "Organic Green Coffee Colombia", "aliases": ["Organic Colombia", "Bio-Rohkaffee Kolumbien"],
        "description": "Washed Arabica; parent product of the Colombian grades.", **COLOMBIAN},
    "organic_colombia_excelso": {
        "name": "Organic Green Coffee Colombia - Excelso EP", "aliases": ["Excelso EP", "Excelso"],
        "parent_id": "organic_colombia", **COLOMBIAN},
    "organic_colombia_supremo": {
        "name": "Organic Green Coffee Colombia - Supremo 17/18", "aliases": ["Supremo 17/18", "Supremo"],
        "parent_id": "organic_colombia", **COLOMBIAN},
    "organic_peru": {
        "name": "Organic Green Coffee Peru", "aliases": ["Organic Peru", "Bio-Rohkaffee Peru"],
        "description": "Washed Arabica.", "default_manufacturer": "peru_sac", "default_site": "cajamarca_mill",
        "approved_manufacturers": ["peru_sac"], "approved_sites": ["cajamarca_mill"]},
    "brazil_natural": {
        "name": "Green Coffee Brazil Natural", "aliases": ["Brazil Natural", "Rohkaffee Brasilien"],
        "description": "Natural Arabica bought from a partner farm; not organic.",
        "default_manufacturer": "brazil_partner", "default_site": "brazil_farm",
        "approved_manufacturers": ["brazil_partner"], "approved_sites": ["brazil_farm"]},
}

# The invented buyers who send the demo questionnaires.
CUSTOMERS = {
    "muster_roesterei": {"name": "Muster Rösterei", "legal_name": "Muster Rösterei GmbH"},
    "beispiel_naturkost": {"name": "Beispiel Naturkost", "legal_name": "Beispiel Naturkost GmbH"},
    "sample_roasters": {"name": "Sample Roasters", "legal_name": "Sample Roasters Ltd"},
    "example_foods": {"name": "Example Foods", "legal_name": "Example Foods B.V."},
    "specimen_trading": {"name": "Specimen Trading", "legal_name": "Specimen Trading Inc."},
}

# Placeholder surnames (Mustermann, Beispiel, Ejemplo, Sample) show at once that nobody here is real.
PEOPLE = {
    "erika_mustermann": ("Erika Mustermann", "germany_gmbh"),
    "max_mustermann": ("Max Mustermann", "germany_gmbh"),
    "lena_beispiel": ("Lena Beispiel", "germany_gmbh"),
    "jonas_beispiel": ("Jonas Beispiel", "germany_gmbh"),
    "carlos_ejemplo": ("Carlos Ejemplo", "colombia_sas"),
    "maria_ejemplo": ("María Ejemplo", "colombia_sas"),
    "rosa_modelo": ("Rosa Modelo", "peru_sac"),
    "sam_sample": ("Sam Sample", "usa_llc"),
}

EU_TEAM = {"respondent": ("entity", "germany_gmbh"), "logistics_site": ("site", "musterlager"), "market": ("market", "eu")}
GENERAL_PRODUCER = {"manufacturer": ("entity", "colombia_sas"), "production_site": ("site", "colombia_general")}
PROFILES = {
    "general_eu_supplier": ("General EU supplier questionnaire", {**EU_TEAM, **GENERAL_PRODUCER}),
    "eu_organic_colombia": ("EU questionnaire, organic Colombia", {**EU_TEAM, **GENERAL_PRODUCER, "product": ("product", "organic_colombia")}),
    "eu_organic_peru": ("EU questionnaire, organic Peru", {
        **EU_TEAM, "manufacturer": ("entity", "peru_sac"), "production_site": ("site", "cajamarca_mill"),
        "product": ("product", "organic_peru")}),
    "eu_brazil_natural": ("EU questionnaire, Brazil natural", {
        **EU_TEAM, "manufacturer": ("entity", "brazil_partner"), "production_site": ("site", "brazil_farm"),
        "product": ("product", "brazil_natural")}),
    "us_supplier": ("US supplier questionnaire", {
        "respondent": ("entity", "usa_llc"), **GENERAL_PRODUCER, "market": ("market", "us")}),
}
