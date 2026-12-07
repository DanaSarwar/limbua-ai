"""The demo questionnaires: what each asks, in which layout, and for which setup.

Every question is worded by us; the layouts are the kinds real customers send (a
bilingual Word table with tick boxes, a Word specification with content
controls, an Excel sheet with drop-down cells, a Google-Sheets export with
TRUE/FALSE boxes, a Word form with writing lines and "( ) Yes" markers).

A row names the meaning that answers it. The filled version takes that answer
from the demo Knowledge, so it holds what a careful employee would write. A row
without a meaning stays blank in the filled version too: Knowledge does not
support an answer there (an expired or missing certificate, a detail the partner
farm never declared). Signatures, stamps and bank details always stay manual.

Row kinds:
    ("h", text)                         a heading
    ("t", label, meaning)               a text answer
    ("c", label, meaning)               a Yes/No answer
    ("grid", headings, rows)            a table: each row is (label, [meaning per column])
    ("sign", label)                     manual: signature or stamp
"""

from typing import NamedTuple


class Form(NamedTuple):
    name: str                 # also the answer key's name
    file: str                 # without extension
    kind: str                 # word_table, word_controls, excel_dropdowns, excel_boxes, word_lines
    language: str             # the language the filled version is written in
    title: str
    rows: list
    product: str | None = None
    respondent: str | None = None
    signer: str = "erika_mustermann"
    held_out: bool = False


def contact_columns(role: str, number: str = "") -> list[str]:
    return [f"contact.{role}.{detail}{number}" for detail in ("name", "phone", "email")]


MUSTER_ROESTEREI = Form(
    "muster_roesterei", "Muster_Roesterei_Lieferantenselbstauskunft", "word_table", "de",
    "Lieferantenselbstauskunft / Supplier self-assessment", [
        ("h", "1. Unternehmen / Company"),
        ("t", "Firmenname / Company name", "organization.legal_name"),
        ("t", "Straße und Hausnummer / Street", "organization.address.street"),
        ("t", "Postleitzahl / Postal code", "organization.address.postal_code"),
        ("t", "Ort / City", "organization.address.city"),
        ("t", "Land / Country", "organization.address.country"),
        ("t", "Telefon / Phone", "organization.phone"),
        ("t", "E-Mail", "organization.email.general"),
        ("t", "Internetseite / Website", "organization.website"),
        ("t", "USt-IdNr. / VAT number", "organization.tax.vat_id"),
        ("t", "Handelsregister / Trade register", "organization.registration.number"),
        ("t", "Geschäftsführung / Managing director", "organization.legal_representative"),
        ("h", "2. Ansprechpartner / Contacts"),
        ("grid", ["Funktion / Role", "Name", "Telefon / Phone", "E-Mail"], [
            ("Qualität / Quality", contact_columns("quality")),
            ("Vertrieb / Sales", contact_columns("sales")),
            ("Notfall 24 h / Emergency 24 h", contact_columns("emergency")),
            ("Notfall Vertretung / Emergency deputy", contact_columns("emergency", ".2")),
        ]),
        ("h", "3. Zertifizierung des Herstellers / Certification of the producer"),
        ("c", "IFS Food", "certification.ifs.manufacturer_active"),
        ("c", "BRCGS", None),                                   # not known for the Colombian producer
        ("c", "EU-Bio / EU organic", "certification.eu_organic.manufacturer_active"),
        ("c", "Naturland", None),                               # expired in 2025
        ("c", "Fair for Life", "certification.fair_for_life.active"),
        ("c", "ISO 9001", "certification.iso_9001.active"),     # the company states: not certified
        ("h", "4. Qualität / Quality"),
        ("c", "HACCP-System eingeführt? / HACCP system in place?", "food_safety.haccp.implemented"),
        ("c", "Rückverfolgbarkeit gewährleistet? / Traceability in place?", "traceability.system.available"),
        ("t", "Wie oft wird die Rückverfolgbarkeit getestet? / How often is traceability tested?", "traceability.test.frequency"),
        ("c", "Werden gentechnisch veränderte Produkte verarbeitet? / Are GM products handled?", "production.gmo_products.processed"),
        ("c", "Gibt es eine Glas- und Hartplastikregelung? / Glass and hard plastic policy?", "foreign_body.glass_hard_plastic_policy"),
        ("t", "Schädlingsbekämpfung durch / Pest control by", "hygiene.pest_control.provider"),
        ("c", "Gab es Rückrufe? / Any recalls?", "quality.recall.event_occurred"),
        ("h", "5. Bankverbindung / Bank details"),
        ("t", "Bank", None), ("t", "IBAN", None), ("t", "BIC", None),
        ("h", "6. Bestätigung / Confirmation"),
        ("t", "Ort / Place", "questionnaire.completion.place"),
        ("t", "Datum / Date", "questionnaire.signer.date"),
        ("t", "Name", "questionnaire.signer.name"),
        ("t", "Funktion / Position", "questionnaire.signer.function"),
        ("sign", "Unterschrift und Stempel / Signature and stamp"),
    ])

ALLERGEN_ROWS = [
    ("Glutenhaltiges Getreide", "gluten_cereals"), ("Krebstiere", "crustaceans"), ("Eier", "eggs"), ("Fisch", "fish"),
    ("Erdnüsse", "peanuts"), ("Soja", "soybeans"), ("Milch", "milk"), ("Schalenfrüchte", "tree_nuts"),
    ("Sellerie", "celery"), ("Senf", "mustard"), ("Sesam", "sesame"), ("Sulfite", "sulphites"),
    ("Lupinen", "lupin"), ("Weichtiere", "molluscs"),
]

BEISPIEL_NATURKOST = Form(
    "beispiel_naturkost", "Beispiel_Naturkost_Produktspezifikation", "word_controls", "de",
    "Produktspezifikation Rohware", [
        ("h", "Produkt"),
        ("t", "Produktbezeichnung", "product.name"),
        ("t", "Botanischer Name", "product.botanical_name"),
        ("t", "Ursprungsland", "product.origin.country"),
        ("t", "Anbauregion", "product.origin.region"),
        ("t", "Varietäten", "product.variety"),
        ("t", "Aufbereitung", "product.process.method"),
        ("t", "Qualität und Siebgröße", "product.grade_description"),
        ("t", "Zolltarifnummer", "product.customs_code"),
        ("c", "Bio-Ware", "product.claim.organic"),
        ("h", "Spezifikation"),
        ("t", "Wassergehalt", "product.physical.moisture"),
        ("t", "Defekte", "product.quality.defect_tolerances"),
        ("t", "Ochratoxin A", "product.contaminants.mycotoxin_limits"),
        ("t", "Mindesthaltbarkeit ab Produktion", "product.shelf_life.from_production"),
        ("t", "Restlaufzeit bei Anlieferung", "product.shelf_life.minimum_remaining"),
        ("t", "Lagerbedingungen", "product.storage.conditions"),
        ("t", "Verpackung", "product.packaging.description"),
        ("c", "Gentechnikfrei", "product.claim.gmo_free"),
        ("c", "Bestrahlt", "product.claim.irradiated"),
        ("c", "Vegan", "product.claim.vegan"),
        ("h", "Allergene (Verordnung (EU) Nr. 1169/2011, Anhang II)"),
        ("grid", ["Allergen", "Im Produkt enthalten", "Auf derselben Linie verarbeitet"],
         [(label, [f"product.allergen.{key}.contained", f"product.allergen.{key}.same_line"]) for label, key in ALLERGEN_ROWS]),
        ("h", "Freigabe"),
        ("t", "Name", "questionnaire.signer.name"),
        ("t", "Datum", "questionnaire.signer.date"),
        ("sign", "Unterschrift"),
    ], product="organic_colombia_excelso", signer="max_mustermann")

SAMPLE_ROASTERS = Form(
    "sample_roasters", "Sample_Roasters_Supplier_Approval", "excel_dropdowns", "en",
    "Supplier approval questionnaire", [
        ("h", "Supplier"),
        ("t", "Company name", "organization.legal_name"),
        ("t", "Address", "organization.address.full"),
        ("t", "Phone", "organization.phone"),
        ("t", "Organic control body code", "certification.organic.control_numbers"),
        ("t", "Quality contact", "contact.quality.name"),
        ("t", "Quality contact e-mail", "contact.quality.email"),
        ("h", "Producer"),
        ("t", "Producer name", "manufacturer.legal_name"),
        ("t", "Producer address", "manufacturer.address.full"),
        ("t", "Number of employees", "organization.employee_count"),
        ("c", "Is the producer BRCGS certified?", "certification.brc.manufacturer_active"),
        ("c", "Is the producer IFS certified?", None),               # not known for the Peruvian producer
        ("c", "Is the producer Rainforest Alliance certified?", "certification.rainforest_alliance.active"),
        ("c", "Is the producer certified organic (EU)?", "certification.eu_organic.manufacturer_active"),
        ("h", "Food safety"),
        ("c", "Is a HACCP plan in place?", "food_safety.haccp.implemented"),
        ("t", "Which critical control points do you have?", "food_safety.haccp.oprp_ccp_steps"),
        ("c", "Are magnets fitted on all lines?", "foreign_body.magnets.all_lines"),
        ("t", "How quickly can you give traceability data?", "traceability.information_response_time"),
        ("t", "Pest control provider", "hygiene.pest_control.provider"),
        ("t", "Pest control visits", "hygiene.pest_control.frequency"),
        ("c", "Do you test for heavy metals?", "testing.heavy_metals.analysed"),
        ("h", "Product"),
        ("t", "Product", "product.name"),
        ("t", "Varieties", "product.variety"),
        ("t", "Harvest period", "product.harvest_period"),
        ("t", "Moisture", "product.physical.moisture"),
        ("t", "Cup score", "product.quality.cup_score"),
        ("t", "Shelf life", "product.shelf_life.from_production"),
        ("t", "Bag size", "product.packaging.net_weight"),
        ("c", "Are all coffee plots geolocated (EUDR)?", "sustainability.eudr.plots_geolocated"),
        ("h", "Sign-off"),
        ("t", "Completed by", "questionnaire.signer.name"),
        ("t", "Position", "questionnaire.signer.function"),
        ("t", "Date", "questionnaire.signer.date"),
    ], product="organic_peru")

EXAMPLE_FOODS = Form(
    "example_foods", "Example_Foods_Lieferantenfragebogen", "excel_boxes", "de",
    "Lieferantenfragebogen", [
        ("h", "Lieferant"),
        ("t", "Name des Unternehmens", "organization.legal_name"),
        ("t", "Anschrift", "organization.address.full"),
        ("t", "Allgemeine E-Mail", "organization.email.general"),
        ("t", "E-Mail für Rechnungen", "organization.invoicing.recipient_email"),
        ("box", "Tätigkeit", [("Import", "organization.activity.import"), ("Handel", "organization.activity.trading"),
                               ("Herstellung", None)]),       # the GmbH does not produce: left unticked
        ("h", "Konditionen"),
        ("t", "Währung", "commercial.payment.currency"),
        ("t", "Zahlungsziel", "commercial.payment.terms"),
        ("t", "Incoterm", "commercial.shipment.incoterm"),
        ("h", "Produkt"),
        ("t", "Artikel", "product.name"),
        ("t", "Ursprung", "product.origin.country"),
        ("t", "Aufbereitung", "product.process.method"),
        ("t", "Haltbarkeit", "product.shelf_life.from_production"),
        ("t", "Restlaufzeit bei Lieferung", None),            # the partner farm gave none
        ("c", "Bio-zertifiziert", "product.claim.organic"),
        ("c", "Gentechnikfrei", "product.claim.gmo_free"),
        ("c", "Milch auf derselben Linie", None),             # never declared by the partner farm
        ("h", "Logistik"),
        ("t", "Abholadresse", "logistics.collection_address"),
        ("t", "Abholzeiten", "logistics.collection_hours"),
        ("t", "Palettentyp", "logistics.pallet_type"),
        ("t", "Maximale Palettenhöhe", "logistics.maximum_pallet_height"),
        ("c", "Palettentausch", "logistics.pallet_exchange"),
        ("h", "Bestätigung"),
        ("t", "Name", "questionnaire.signer.name"),
        ("t", "Datum", "questionnaire.signer.date"),
        ("sign", "Unterschrift"),
    ], product="brazil_natural", signer="lena_beispiel", held_out=True)

SPECIMEN_TRADING = Form(
    "specimen_trading", "Specimen_Trading_Vendor_Questionnaire", "word_lines", "en",
    "Vendor questionnaire", [
        ("h", "Vendor information"),
        ("t", "Legal company name", "organization.legal_name"),
        ("t", "Street address", "organization.address.street"),
        ("t", "City", "organization.address.city"),
        ("t", "Phone number", "organization.phone"),
        ("t", "Website", "organization.website"),
        ("t", "Name of the producer", "manufacturer.legal_name"),
        ("t", "Country of production", "manufacturing_site.country"),
        ("h", "24-hour emergency contacts"),
        ("grid", ["", "Name", "Phone", "E-mail"], [
            ("Primary", contact_columns("emergency")),
            ("Secondary", contact_columns("emergency", ".2")),
        ]),
        ("h", "Certification and compliance"),
        ("c", "Is the producer certified to the USDA organic standard (NOP)?", "certification.usda_nop.active"),
        ("c", "Is the producer Kosher certified?", None),        # nothing known: not a "No"
        ("c", "Is the facility registered with the FDA?", None),
        ("c", "Is forced labour prohibited by the producer?", "employment.forced_labour.prohibited"),
        ("c", "Is the coffee free of deforestation after 31 December 2020?", "sustainability.eudr.deforestation_free"),
        ("t", "How is waste disposed of?", "waste.disposal"),
        ("h", "Payment"),
        ("t", "Bank name", None), ("t", "Bank account and routing number", None),
        ("h", "Certification by the vendor"),
        ("t", "Printed name", "questionnaire.signer.name"),
        ("t", "Title", "questionnaire.signer.function"),
        ("t", "Date", "questionnaire.signer.date"),
        ("sign", "Signature"),
    ], respondent="usa_llc", signer="sam_sample", held_out=True)

# The next two were added after the engine work on the five above, as unseen tests
# and for the README pictures: held out like the last two.

FIKTIV_FEINKOST = Form(
    "fiktiv_feinkost", "Fiktiv_Feinkost_Lebensmittelsicherheit", "word_table", "de",
    "Fragebogen Lebensmittelsicherheit / Food safety questionnaire", [
        ("h", "A. Lieferant / Supplier"),
        ("t", "Name des Lieferanten / Supplier name", "organization.legal_name"),
        ("t", "Anschrift / Address", "organization.address.full"),
        ("t", "Hersteller / Producer", "manufacturer.legal_name"),
        ("t", "Anschrift des Herstellers / Producer address", "manufacturer.address.full"),
        ("t", "Anzahl Mitarbeiter / Number of employees", "organization.employee_count"),
        ("h", "B. Ansprechpartner / Contacts"),
        ("grid", ["Funktion / Role", "Name", "Telefon / Phone", "E-Mail"], [
            ("Qualitätssicherung / Quality assurance", contact_columns("quality")),
            ("Produktion / Production", contact_columns("manufacturing")),
            ("Notfall / Emergency", contact_columns("emergency")),
        ]),
        ("h", "C. Zertifikate / Certificates"),
        ("c", "IFS Food", "certification.ifs.manufacturer_active"),
        ("c", "EU-Bio / EU organic", "certification.eu_organic.manufacturer_active"),
        ("c", "Naturland", None),                               # expired in 2025
        ("c", "Koscher / Kosher", None),                        # nothing known: not a "No"
        ("c", "ISO 9001", "certification.iso_9001.active"),
        ("t", "Zertifizierungsstelle IFS / IFS certification body", "certification.ifs.issuer"),
        ("h", "D. HACCP und Hygiene / HACCP and hygiene"),
        ("c", "Ist ein HACCP-Konzept umgesetzt? / Is a HACCP plan in place?", "food_safety.haccp.implemented"),
        ("t", "Kritische Kontrollpunkte / Critical control points", "food_safety.haccp.oprp_ccp_steps"),
        ("t", "Wie oft wird das HACCP-Konzept überprüft? / How often is HACCP reviewed?", "food_safety.haccp.review_frequency"),
        ("t", "Wie oft werden Mitarbeiter geschult? / How often is staff trained?", "food_safety.training.frequency"),
        ("t", "Schutzkleidung / Protective clothing", "hygiene.protective_clothing.description"),
        ("t", "Regelung zu Schmuck / Jewellery rule", "hygiene.jewellery.policy"),
        ("t", "Schädlingsbekämpfung: Häufigkeit / Pest control: frequency", "hygiene.pest_control.frequency"),
        ("h", "E. Fremdkörper und Analysen / Foreign bodies and testing"),
        ("t", "Maßnahmen gegen Fremdkörper / Foreign body measures", "foreign_body.measures.description"),
        ("c", "Werden Metalldetektoren regelmäßig geprüft? / Are metal detectors checked?",
         "foreign_body.metal_detector.checked_and_calibrated"),
        ("c", "Ist das externe Labor nach ISO 17025 akkreditiert? / Is the external lab ISO 17025 accredited?",
         "laboratory.external.iso_17025_accredited"),
        ("t", "Name des externen Labors / External laboratory", "laboratory.external.name"),
        ("t", "Pestizid-Rückstände: letzter Befund / Pesticide residues: last result", None),   # no result on file
        ("h", "F. Rückverfolgbarkeit und Rückruf / Traceability and recall"),
        ("t", "Aufbau der Chargennummer / Batch code format", "traceability.batch_coding.description"),
        ("t", "Wie oft wird ein Rückruf geübt? / How often is a recall tested?", "quality.recall.test_frequency"),
        ("t", "Aufbewahrung von Rückstellmustern / Retained samples kept for", "quality.retained_samples.retention"),
        ("h", "G. Bestätigung / Confirmation"),
        ("t", "Name", "questionnaire.signer.name"),
        ("t", "Funktion / Position", "questionnaire.signer.function"),
        ("t", "Ort, Datum / Place, date", "questionnaire.signer.place_and_date"),
        ("sign", "Unterschrift / Signature"),
    ], product="organic_colombia_supremo", signer="max_mustermann", held_out=True)

PLACEHOLDER_PROVISIONS = Form(
    "placeholder_provisions", "Placeholder_Provisions_Responsible_Sourcing", "excel_dropdowns", "en",
    "Responsible sourcing and product questionnaire", [
        ("h", "Company"),
        ("t", "Supplier name", "organization.legal_name"),
        ("t", "VAT number", "organization.tax.vat_id"),
        ("t", "EORI number", "organization.customs.eori_number"),
        ("t", "Main business activity", "organization.business_role"),
        ("t", "Number of smallholder farmers", "organization.smallholder_farmers"),
        ("t", "Annual turnover", None),                         # not in Knowledge
        ("h", "Ethics and labour"),
        ("c", "Is there a code of conduct?", "employment.code_of_conduct.established"),
        ("c", "Is child labour excluded?", "employment.child_labour.none"),
        ("c", "Are the ILO core labour standards observed?", "employment.ilo_core_labour_standards.observed"),
        ("c", "Is there an anti-bribery policy?", "ethics.anti_bribery.policy"),
        ("c", "Are you a SEDEX member?", "ethics.sedex.member"),
        ("c", "Are you Rainforest Alliance certified?", None),   # Colombia: not certified, not known
        ("h", "Environment"),
        ("c", "Is there a documented environmental policy?", "environment.policy.documented"),
        ("t", "Climate measures", "environment.climate.initiatives_description"),
        ("c", "Has a due diligence statement under the EUDR been made?", "sustainability.eudr.due_diligence"),
        ("c", "Is the coffee deforestation-free?", "sustainability.eudr.deforestation_free"),
        ("h", "Product"),
        ("t", "Product name", "product.name"),
        ("t", "Region of origin", "product.origin.region"),
        ("t", "Growing altitude", "product.growing_altitude"),
        ("t", "Taste profile", "product.sensory.taste"),
        ("t", "Water activity", "product.physical.water_activity"),
        ("t", "Heavy metal limits", "product.contaminants.heavy_metal_limits"),
        ("t", "Remaining shelf life on delivery", "product.shelf_life.minimum_remaining"),
        ("c", "Is the product suitable for vegans?", "product.claim.vegan"),
        ("c", "Is the product Halal certified?", None),          # no Halal certificate on file
        ("h", "Insurance"),
        ("c", "Do you hold product liability insurance?", "insurance.product_and_public_liability.active"),
        ("t", "Coverage limit", "insurance.product_liability.coverage_limit"),
        ("h", "Sign-off"),
        ("t", "Name", "questionnaire.signer.name"),
        ("t", "E-mail", "questionnaire.signer.email"),
        ("t", "Date", "questionnaire.signer.date"),
    ], product="organic_colombia", held_out=True)

FORMS = [MUSTER_ROESTEREI, BEISPIEL_NATURKOST, SAMPLE_ROASTERS, EXAMPLE_FOODS, SPECIMEN_TRADING,
         FIKTIV_FEINKOST, PLACEHOLDER_PROVISIONS]
