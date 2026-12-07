"""What questionnaires ask: every question meaning of the demo, worded by us.

One line per meaning: ID | label | English question | German question | answer kind.
The heading above a group names who the answer is about and its topic. A "*" after
the kind marks a meaning that only fits when the form's section names that topic
("How often is it reviewed?" says nothing on its own).
"""

import json
from pathlib import Path

from knowledge.employees import role_intents

# Words every food supplier shares (topics, responsibilities, markets, standards): no company data.
VOCABULARY = Path(__file__).with_name("vocabulary.json")

RESPONSE_TYPES = {"status": "boolean", "quantity": "quantity", "number": "number", "list": "list"}

MEANINGS = """
# respondent company
organization.legal_name | Legal company name | What is the legal name of your company? | Wie lautet der Firmenname? | name
organization.address.full | Full company address | What is the full company address? | Wie lautet die vollständige Firmenanschrift? | text
organization.address.street | Street and number | Street and house number | Straße und Hausnummer | text
organization.address.postal_code | Postal code | Postal code | Postleitzahl | text
organization.address.city | City | City | Ort | text
organization.address.country | Country | Country | Land | text
organization.phone | Company phone | Company telephone number | Telefonnummer der Firma | text
organization.fax | Company fax | Company fax number | Faxnummer der Firma | text
organization.email.general | General e-mail | General e-mail address | Allgemeine E-Mail-Adresse | text
organization.website | Website | Company website | Internetseite | text
organization.tax.vat_id | VAT ID | VAT identification number | Umsatzsteuer-Identifikationsnummer | text
organization.registration.number | Trade register number | Trade register entry | Handelsregisternummer | text
organization.customs.eori_number | EORI number | EORI number | EORI-Nummer | text
organization.legal_representative | Legal representative | Who legally represents the company? | Wer vertritt die Firma gesetzlich? | text
organization.business_role | Role in the supply chain | What is your role in the supply chain? | Welche Rolle haben Sie in der Lieferkette? | text
organization.activity.import | Importing | Does your company import goods? | Sind Sie Importeur? | status
organization.activity.trading | Trading | Is your company a trader? | Sind Sie Händler? | status
organization.activity.distributor | Distribution | Is your company a distributor? | Sind Sie Distributor? | status
commercial.customer_base | Customer base | Who are your customers? | Wer sind Ihre Kunden? | description
commercial.sales_regions | Sales regions | In which regions do you sell? | In welchen Regionen verkaufen Sie? | description
# manufacturer company
manufacturer.legal_name = organization.legal_name | Manufacturer legal name | What is the name of the manufacturer? | Wie heißt der Hersteller? | name
manufacturer.address.full = organization.address.full | Manufacturer address | What is the address of the manufacturer? | Wie lautet die Anschrift des Herstellers? | text
organization.activity.manufacturer | Manufacturing | Does the company produce goods itself? | Produziert die Firma selbst? | status
organization.description | Company description | Describe the producing company | Beschreiben Sie das produzierende Unternehmen | description
organization.employee_count | Number of employees | How many people does the producer employ? | Wie viele Mitarbeitende hat der Hersteller? | quantity
organization.smallholder_farmers | Contracted farmers | How many farmers supply the producer? | Wie viele Bauern beliefern den Hersteller? | quantity
# respondent product_identity
organization.product_portfolio | Product range | Which products do you offer? | Welche Produkte bieten Sie an? | list
# production_site company
manufacturing_site.country = organization.address.country | Production country | In which country is the production site? | In welchem Land liegt die Produktionsstätte? | text
# production_site facility
manufacturing_site.name = facility.name | Production site name | What is the production site called? | Wie heißt die Produktionsstätte? | name
manufacturing_site.address = facility.address.full | Production site address | Where is the production site? | Wo liegt die Produktionsstätte? | text
facility.established_year | Year the site opened | Since when has the site been operating? | Seit wann besteht der Standort? | number
# respondent commercial
commercial.payment.currency | Invoice currency | In which currency do you invoice? | In welcher Währung berechnen Sie? | text
commercial.payment.terms | Payment terms | What are your payment terms? | Wie lauten die Zahlungsbedingungen? | text
commercial.shipment.incoterm | Incoterm | Which Incoterm applies? | Welcher Incoterm gilt? | text
# respondent finance
organization.invoicing.recipient_email | Invoice e-mail address | Which e-mail address handles invoices? | An welche E-Mail-Adresse gehen Rechnungen? | text*
finance.bank.name | Bank name (restricted) | Bank name | Name der Bank | name
finance.bank.iban | IBAN (restricted) | IBAN | IBAN | text
finance.bank.bic | BIC (restricted) | BIC | BIC | text
# respondent insurance
insurance.product_and_public_liability.active | Liability insurance | Do you have product liability insurance? | Besteht eine Produkthaftpflichtversicherung? | status
insurance.product_liability.coverage_limit | Insured amount | What is the insured amount of your product liability insurance? | Wie hoch ist die Deckungssumme der Produkthaftpflicht? | quantity
# signer questionnaire_completion
questionnaire.signer.name = person.name | Signer name | Name of the person signing | Name der unterzeichnenden Person | name
questionnaire.signer.function = person.function | Signer position | Position of the person signing | Funktion der unterzeichnenden Person | text
questionnaire.signer.email = person.email | Signer e-mail | E-mail of the person signing | E-Mail der unterzeichnenden Person | text
questionnaire.signer.phone = person.phone | Signer phone | Phone of the person signing | Telefon der unterzeichnenden Person | text
# respondent questionnaire_completion
questionnaire.completion.place | Place of completion | Place of signature | Ort der Unterschrift | text
# respondent contacts
contact.emergency.availability | Emergency contact availability | When can the emergency contact be reached? | Wann ist der Notfallkontakt erreichbar? | text
# logistics_site logistics
logistics.collection_address | Collection address | From which address are goods collected? | Wie lautet die Abholadresse? | text
logistics.collection_hours | Collection hours | When can goods be collected? | Wann können Waren abgeholt werden? | text
logistics.pallet_type | Pallet type | Which pallets do you use? | Welche Paletten verwenden Sie? | text
logistics.maximum_pallet_height | Maximum pallet height | What is the maximum pallet height? | Wie hoch sind die Paletten maximal? | quantity
logistics.pallet_exchange | Pallet exchange | Do you exchange pallets? | Findet ein Palettentausch statt? | status
# manufacturer logistics
logistics.transport.food_safety_requirements | Transport hygiene requirements | Are there food safety requirements for transport? | Gibt es Hygienevorgaben für den Transport? | status
logistics.storage.own | Own warehouse | Does the producer have its own warehouse? | Hat der Hersteller ein eigenes Lager? | status
logistics.preloading_checks | Checks before loading | What is checked before loading? | Was wird vor der Beladung geprüft? | description
# manufacturer food_safety
food_safety.haccp.implemented | HACCP system | Is a HACCP system in place? | Ist ein HACCP-System eingeführt? | status
food_safety.haccp.codex_alimentarius | HACCP follows Codex Alimentarius | Does the HACCP system follow Codex Alimentarius? | Entspricht das HACCP-System dem Codex Alimentarius? | status
food_safety.ccp.list_available | List of critical control points | Are the critical control points listed? | Gibt es eine Liste der kritischen Kontrollpunkte? | status
food_safety.haccp.oprp_ccp_steps | Critical control points | Which critical control points exist? | Welche kritischen Kontrollpunkte gibt es? | text
food_safety.haccp.review_frequency | HACCP review frequency | How often is the HACCP plan reviewed? | Wie oft wird der HACCP-Plan überprüft? | description
food_safety.haccp.team | HACCP team | Who belongs to the HACCP team? | Wer gehört zum HACCP-Team? | description
production.gmo_products.processed | GMO handled at the site | Are genetically modified products handled? | Werden gentechnisch veränderte Produkte verarbeitet? | status
production.irradiated_food.handled | Irradiated food handled at the site | Is irradiated food handled? | Werden bestrahlte Lebensmittel gehandhabt? | status
# manufacturer food_safety_training
food_safety.training.program | Food safety training | Are employees trained in food safety? | Werden Mitarbeitende in Lebensmittelsicherheit geschult? | status
food_safety.training.frequency | Training frequency | How often does training take place? | Wie oft finden Schulungen statt? | frequency*
# manufacturer quality_management_system
quality.qms.available | Quality management system | Is there a quality management system? | Gibt es ein Qualitätsmanagementsystem? | status
quality.qms.review_frequency | QMS review frequency | How often is the system reviewed? | Wie oft wird das System überprüft? | frequency*
# manufacturer quality_management
quality.manual.documented | Quality manual | Is there a written quality manual? | Gibt es ein Qualitätshandbuch? | status
quality.crisis_management.procedure | Crisis management | Is there a crisis management procedure? | Gibt es ein Krisenmanagement? | status
quality.gmp.compliant | Good manufacturing practice | Do you follow good manufacturing practice? | Wird die Gute Herstellungspraxis eingehalten? | status
quality.food_fraud.vulnerability_assessment | Food fraud assessment | Has vulnerability to food fraud been assessed? | Wurde die Anfälligkeit für Lebensmittelbetrug bewertet? | status
quality.batch_release.procedure | Batch release | How are batches released? | Wie werden Chargen freigegeben? | description
quality.records.retention_period | Record retention | How long are records kept? | Wie lange werden Aufzeichnungen aufbewahrt? | description
quality.audit.customer_consent | Customer audits | May customers audit the site? | Dürfen Kunden den Betrieb auditieren? | status
quality.food_fraud.event_occurred | Past food fraud cases | Have there been cases of food fraud? | Gab es Fälle von Lebensmittelbetrug? | status
food_defense.site_security.description | Site security | How is the site secured against unauthorised access? | Wie ist der Betrieb gegen unbefugten Zutritt gesichert? | description
# manufacturer internal_audits
quality.internal_audits.performed | Internal audits | Are internal audits carried out? | Werden interne Audits durchgeführt? | status
quality.internal_audits.frequency | Internal audit frequency | How often are the audits carried out? | Wie oft finden die Audits statt? | frequency*
# manufacturer recall
quality.recall.event_occurred | Past recalls | Has there been a product recall? | Gab es einen Produktrückruf? | status
quality.recall.test_frequency | Recall test frequency | How often is the procedure tested? | Wie oft wird das Verfahren getestet? | frequency*
customer_notification.recall_within_four_hours | Recall notice within four hours | Are customers told of a recall within four hours? | Werden Kunden bei einem Rückruf binnen vier Stunden informiert? | status
# manufacturer complaints
quality.complaints.procedure | Complaint handling | Is there a complaints procedure? | Gibt es ein Reklamationsverfahren? | status
quality.complaints.description | Complaint process | How are complaints handled? | Wie werden Reklamationen bearbeitet? | description
# manufacturer nonconformance
quality.nonconforming_products.procedure | Non-conforming products | Is there a procedure for non-conforming products? | Gibt es ein Verfahren für fehlerhafte Produkte? | status
# manufacturer supplier_management
supplier_management.approval_procedure | Supplier approval | Are suppliers approved by a set procedure? | Gibt es ein Verfahren zur Lieferantenzulassung? | status
supplier_management.approval_description | Supplier approval process | How are suppliers approved? | Wie werden Lieferanten zugelassen? | description
# manufacturer traceability
traceability.system.available | Traceability system | Is there a traceability system? | Gibt es ein System zur Rückverfolgbarkeit? | status
traceability.system.description | Traceability process | How does traceability work? | Wie funktioniert die Rückverfolgbarkeit? | description
traceability.batch_coding.description | Batch code | How is the batch code built? | Wie ist die Chargennummer aufgebaut? | description
traceability.test.frequency | Traceability test frequency | How often is it tested? | Wie oft wird sie getestet? | frequency*
traceability.information_response_time | Traceability response time | How quickly can traceability data be provided? | Wie schnell liegen Daten zur Rückverfolgung vor? | quantity
# manufacturer customer_notification
customer_notification.product_changes | Notice of product changes | Are customers told about product changes? | Werden Kunden über Produktänderungen informiert? | status
customer_notification.certification_changes | Notice of certificate changes | Are customers told about certificate changes? | Werden Kunden über Änderungen bei Zertifikaten informiert? | status
# manufacturer raw_material_control
quality.raw_material.control_procedure | Incoming raw material checks | How are deliveries checked? | Wie werden Anlieferungen geprüft? | description*
quality.raw_material.approved_before_release | Raw material release | Is raw material released only after a check? | Wird Rohware erst nach einer Prüfung freigegeben? | status
receiving.sampling_procedure | Sampling of deliveries | How are incoming lots sampled? | Wie werden eingehende Partien beprobt? | description
# manufacturer finished_product_control
quality.final_product.specifications_available | Finished product specifications | Are specifications available? | Liegen Spezifikationen vor? | status*
quality.retained_samples.retention | Retained samples | How long are retained samples kept? | Wie lange werden Rückstellmuster aufbewahrt? | description
# manufacturer testing
laboratory.external.approved | External laboratory | Do you use an external laboratory? | Wird ein externes Labor beauftragt? | status
laboratory.external.iso_17025_accredited | Laboratory accreditation | Is the external laboratory accredited to ISO 17025? | Ist das externe Labor nach ISO 17025 akkreditiert? | status
laboratory.external.name | Laboratory name | Which laboratory do you use? | Welches Labor beauftragen Sie? | name
laboratory.in_house_available | In-house laboratory | Is there an in-house laboratory? | Gibt es ein eigenes Labor? | status
testing.analysis_frequency | Analysis frequency | How often are products analysed? | Wie oft werden Produkte analysiert? | description
testing.heavy_metals.analysed | Heavy metal analysis | Are products tested for heavy metals? | Werden Produkte auf Schwermetalle untersucht? | status
# manufacturer hygiene
hygiene.cleaning.documented | Cleaning plan | Is cleaning planned and documented? | Wird die Reinigung geplant und dokumentiert? | status
hygiene.cleaning.responsibility | Cleaning responsibility | Who cleans the production area? | Wer reinigt die Produktion? | description
hygiene.potable_water.documented | Drinking water quality | Is drinking water quality verified? | Wird die Trinkwasserqualität nachgewiesen? | status
# manufacturer rinse_water
hygiene.rinse_water.analysis_frequency | Rinse water analysis frequency | How often is the water analysed? | Wie oft wird das Wasser untersucht? | frequency*
# manufacturer pest_control
hygiene.pest_control.documented | Pest control | Is pest control documented? | Ist die Schädlingsbekämpfung dokumentiert? | status
hygiene.pest_control.provider | Pest control provider | Which company carries out pest control? | Welche Firma führt die Schädlingsbekämpfung durch? | name
hygiene.pest_control.frequency | Pest control frequency | How often are inspections made? | Wie oft finden Kontrollen statt? | frequency*
# manufacturer personnel_hygiene
hygiene.staff.requirements | Staff hygiene rules | Are there hygiene rules for staff? | Gibt es Hygieneregeln für das Personal? | status
hygiene.protective_clothing.description | Protective clothing | Which protective clothing is worn? | Welche Schutzkleidung wird getragen? | description
hygiene.jewellery.policy | Jewellery rule | May jewellery be worn? | Darf Schmuck getragen werden? | description
# manufacturer foreign_bodies
foreign_body.glass_hard_plastic_policy | Glass and hard plastic policy | Is there a glass and hard plastic policy? | Gibt es eine Regelung für Glas und Hartplastik? | status
foreign_body.measures.description | Foreign body measures | Which measures prevent foreign bodies? | Welche Maßnahmen verhindern Fremdkörper? | description
foreign_body.magnets.all_lines | Magnets | Are magnets installed on all lines? | Sind an allen Linien Magnete eingebaut? | status
foreign_body.sieves_filters.used | Sieves | Are sieves used? | Werden Siebe eingesetzt? | status
foreign_body.metal_detector.checked_and_calibrated | Metal detector checks | Is the metal detector checked and calibrated? | Wird der Metalldetektor geprüft und kalibriert? | status
# manufacturer facility
facility.maintenance.plan | Maintenance plan | Is there a maintenance plan? | Gibt es einen Wartungsplan? | status
facility.calibration.program | Calibration programme | Are measuring devices calibrated? | Werden Messgeräte kalibriert? | status
# manufacturer storage_and_shelf_life
storage.off_floor | Storage off the floor | Are goods stored off the floor? | Werden Waren mit Bodenabstand gelagert? | status
storage.quarantine_area | Quarantine area | Is there a quarantine area? | Gibt es einen Sperrbereich? | status
logistics.storage.humidity_controlled | Humidity control | Is warehouse humidity controlled? | Wird die Luftfeuchte im Lager überwacht? | status
# manufacturer allergens
allergen.management.plan | Allergen management | Is there an allergen management plan? | Gibt es ein Allergenmanagement? | status
allergen.written_statement.available | Allergen statement | Is a written allergen statement available? | Liegt eine schriftliche Allergenerklärung vor? | status
# respondent allergens
allergen.facility.present.yes_no | Allergens at the facility | Are any allergens present at the facility? | Sind im Betrieb Allergene vorhanden? | status
# manufacturer regulatory_compliance
regulatory.products.eu_2023_915_compliant | EU contaminant limits | Do products meet Regulation (EU) 2023/915 on contaminants? | Halten die Produkte die Verordnung (EU) 2023/915 ein? | status
regulatory.pesticide_legislation.compliant | Pesticide limits | Do products meet EU pesticide limits? | Halten die Produkte die EU-Pestizidgrenzwerte ein? | status
sustainability.eudr.plots_geolocated | EUDR plot coordinates | Are the coordinates of all coffee plots recorded (EUDR)? | Sind die Koordinaten aller Kaffeeflächen erfasst (EUDR)? | status
sustainability.eudr.deforestation_free | EUDR deforestation-free | Is the coffee free of deforestation after 31 December 2020? | Ist der Kaffee frei von Entwaldung nach dem 31. Dezember 2020? | status
# respondent regulatory_compliance
sustainability.eudr.due_diligence | EUDR due diligence statement | Do you submit due diligence statements under the EU Deforestation Regulation? | Geben Sie Sorgfaltserklärungen nach der EU-Entwaldungsverordnung ab? | status
# manufacturer organic
organization.organic_products.produced | Organic production | Does the producer make organic products? | Stellt der Hersteller Bio-Produkte her? | status
organic.internal_control_system.active | Internal control system | Is there an internal control system for farmers? | Gibt es ein internes Kontrollsystem für die Bauern? | status*
# manufacturer environment
environment.policy.documented | Environmental policy | Is there a written environmental policy? | Gibt es eine schriftliche Umweltpolitik? | status
environment.legislation.compliant | Environmental law | Do you comply with environmental law? | Halten Sie das Umweltrecht ein? | status
environment.climate.initiatives_description | Climate measures | What do you do for the climate? | Was tun Sie für das Klima? | description
waste.disposal | Waste disposal | How is waste disposed of? | Wie werden Abfälle entsorgt? | description
# manufacturer employment_and_human_rights
employment.forced_labour.prohibited | No forced labour | Is forced labour prohibited? | Ist Zwangsarbeit verboten? | status
employment.child_labour.none | No child labour | Is child labour excluded? | Ist Kinderarbeit ausgeschlossen? | status
employment.minimum_age.policy | Minimum age | Is there a minimum working age? | Gibt es ein Mindestalter für die Beschäftigung? | status
employment.equal_opportunity.policy | Equal opportunity | Is there an equal opportunity policy? | Gibt es Regeln zur Gleichbehandlung? | status
employment.code_of_conduct.established | Code of conduct | Is there a code of conduct? | Gibt es einen Verhaltenskodex? | status
employment.ilo_core_labour_standards.observed | ILO core standards | Are the ILO core labour standards observed? | Werden die ILO-Kernarbeitsnormen eingehalten? | status
# manufacturer ethics
ethics.anti_bribery.policy | Anti-bribery policy | Is there an anti-bribery policy? | Gibt es Regeln gegen Bestechung? | status
ethics.sedex.member | Sedex membership | Are you a Sedex member? | Sind Sie Sedex-Mitglied? | status
# manufacturer certifications
certification.ifs.issuer | IFS certification body | Who issued the IFS certificate? | Wer hat das IFS-Zertifikat ausgestellt? | name
certification.brc.issuer | BRC certification body | Who issued the BRC certificate? | Wer hat das BRC-Zertifikat ausgestellt? | name
# respondent organic
certification.organic.control_numbers | Organic control body code | What is the code of your organic control body? | Wie lautet die Öko-Kontrollstellennummer? | text
# product product_identity
product.name | Product name | Product name | Produktbezeichnung | name
product.description | Product description | Describe the product | Produktbeschreibung | description
product.origin.country | Country of origin | Country of origin | Ursprungsland | text
product.origin.region | Growing region | Growing region | Anbauregion | text
product.botanical_name | Botanical name | Botanical name | Botanischer Name | text
product.variety | Varieties | Coffee varieties | Kaffeevarietäten | text
product.customs_code | Customs code | Customs tariff number | Zolltarifnummer | text
product.grade_description | Grade and screen size | Grade and screen size | Qualitätsstufe und Siebgröße | text
product.growing_altitude | Growing altitude | At which altitude does the coffee grow? | In welcher Höhe wächst der Kaffee? | text
product.harvest_period | Harvest period | When is the harvest? | Wann ist die Ernte? | text
product.intended_use | Intended use | What is the intended use? | Wofür ist das Produkt bestimmt? | description
# product product_composition
product.ingredients | Ingredients | List of ingredients | Zutatenliste | text
product.process.method | Processing method | How is the coffee processed? | Wie wird der Kaffee aufbereitet? | description
product.processing_aids.used | Processing aids | Are processing aids used? | Werden Verarbeitungshilfsstoffe eingesetzt? | status
product.claim.preservatives | Preservatives | Does the product contain preservatives? | Enthält das Produkt Konservierungsstoffe? | status
# product regulatory_claims
product.claim.organic | Organic product | Is the product organic? | Ist das Produkt Bio? | status
product.claim.gmo_free | GMO-free | Is the product free of genetically modified organisms? | Ist das Produkt gentechnikfrei? | status
product.claim.contains_gmo = !product.claim.gmo_free | Contains GMO | Does the product contain genetically modified organisms? | Enthält das Produkt gentechnisch veränderte Organismen? | status
product.claim.not_irradiated | Not irradiated | Is the product free of ionising radiation treatment? | Ist das Produkt unbestrahlt? | status
product.claim.irradiated = !product.claim.not_irradiated | Irradiated | Has the product been irradiated? | Wurde das Produkt bestrahlt? | status
product.claim.nanoparticle_free | Nanoparticle-free | Is the product free of nanoparticles? | Ist das Produkt frei von Nanopartikeln? | status
# product dietary_suitability
product.claim.vegan | Vegan | Is the product vegan? | Ist das Produkt vegan? | status
product.claim.vegetarian | Vegetarian | Is the product vegetarian? | Ist das Produkt vegetarisch? | status
product.claim.gluten_free | Gluten-free | Is the product gluten-free? | Ist das Produkt glutenfrei? | status
product.claim.lactose_free | Lactose-free | Is the product lactose-free? | Ist das Produkt laktosefrei? | status
# product product_safety
product.ready_to_eat | Ready to eat | Is the product ready to eat? | Ist das Produkt verzehrfertig? | status
# product storage_and_shelf_life
product.shelf_life.from_production | Shelf life | Total shelf life from production | Haltbarkeit ab Produktion | quantity
product.shelf_life.minimum_remaining | Remaining shelf life | Minimum remaining shelf life on delivery | Restlaufzeit bei Anlieferung | quantity
product.storage.conditions | Storage conditions | How should the product be stored? | Wie ist das Produkt zu lagern? | text
# product packaging
product.packaging.net_weight | Net weight | Net weight per bag | Nettogewicht pro Sack | text
product.packaging.primary_material | Primary packaging | Material of the primary packaging | Material der Primärverpackung | text
product.packaging.description | Packaging | Describe the packaging | Beschreiben Sie die Verpackung | description
# product technical_specification
product.physical.moisture | Moisture | Moisture content | Wassergehalt | text
product.physical.water_activity | Water activity | Water activity | Wasseraktivität (aw-Wert) | text
product.quality.defect_tolerances | Defects | Permitted number of defects | Zulässige Anzahl an Defekten | text
product.quality.cup_score | Cup score | Cupping score | Cupping-Punktzahl | text
product.sensory.appearance | Appearance | Appearance | Aussehen | text
product.sensory.odour | Smell | Smell | Geruch | text
product.sensory.taste | Taste in the cup | Taste | Geschmack | text
# product chemical_contaminants
product.contaminants.mycotoxin_limits | Ochratoxin A limit | Limit for ochratoxin A | Grenzwert für Ochratoxin A | text
product.contaminants.heavy_metal_limits | Heavy metal limits | Limits for heavy metals | Grenzwerte für Schwermetalle | text
# product foreign_bodies
product.foreign_body.metal_detection | Metal detection of the product | Does the product pass a metal detector? | Durchläuft das Produkt einen Metalldetektor? | status
# product allergens
product.allergens.contains | Allergens contained | Which allergens does the product contain? | Welche Allergene enthält das Produkt? | list
"""

# The 14 groups EU law requires on labels. Each gets two meanings: in the product, on the same line.
ALLERGENS = {
    "gluten_cereals": ("cereals containing gluten", "glutenhaltiges Getreide"), "crustaceans": ("crustaceans", "Krebstiere"),
    "eggs": ("eggs", "Eier"), "fish": ("fish", "Fisch"), "peanuts": ("peanuts", "Erdnüsse"),
    "soybeans": ("soybeans", "Soja"), "milk": ("milk", "Milch"), "tree_nuts": ("tree nuts", "Schalenfrüchte"),
    "celery": ("celery", "Sellerie"), "mustard": ("mustard", "Senf"), "sesame": ("sesame", "Sesam"),
    "sulphites": ("sulphites", "Sulfite"), "lupin": ("lupin", "Lupinen"), "molluscs": ("molluscs", "Weichtiere"),
}


def _meaning(identifier, predicate, role, topic, label, english, german, kind):
    inverted = predicate.startswith("!")
    needs_topic = kind.endswith("*")
    kind = kind.rstrip("*")
    meaning = {
        "label": label, "category": topic, "questions": {"en": [english], "de": [german]},
        "selector": {"subject_role": role, "predicate": predicate.lstrip("!")},
        "response_type": RESPONSE_TYPES.get(kind, "text"),
        "semantics": {"topic": topic, "answer_kind": kind, "requires_topic_context": needs_topic}}
    if inverted:
        meaning["value_transform"] = "invert_boolean"
    return identifier, meaning


def written_meanings() -> dict:
    """The meanings listed above."""
    meanings, role, topic = {}, "", ""
    for line in MEANINGS.strip().splitlines():
        if line.startswith("#"):
            role, topic = line[1:].split()
            continue
        identifier, label, english, german, kind = (part.strip() for part in line.split("|"))
        identifier, _, predicate = (part.strip() for part in identifier.partition("="))
        key, meaning = _meaning(identifier, predicate or identifier, role, topic, label, english, german, kind)
        if key in meanings:
            raise ValueError(f"Meaning {key} is written twice.")
        meanings[key] = meaning
    return meanings


def allergen_meanings() -> dict:
    meanings = {}
    for allergen, (english, german) in ALLERGENS.items():
        for suffix, label, question, frage in (
                ("contained", f"Contains {english}", f"Does the product contain {english}?", f"Enthält das Produkt {german}?"),
                ("same_line", f"{english.capitalize()} on the same line", f"Are {english} processed on the same line?",
                 f"Wird auf derselben Linie {german} verarbeitet?")):
            identifier = f"product.allergen.{allergen}.{suffix}"
            key, meaning = _meaning(identifier, identifier, "product", "allergens", label, question, frage, "status")
            meanings[key] = meaning
    return meanings


def certificate_status_meanings(certificates: dict) -> dict:
    """ "Is this certificate current?" for every standard and everyone who may hold it."""
    meanings = {}
    for scheme, certificate in certificates.items():
        name = certificate["display_name"]
        for role, identifier in certificate.get("status_intents", {}).items():
            who = role.replace("_", " ")
            key, meaning = _meaning(
                identifier, f"certification.{scheme}.active", role, "certifications",
                f"{name} certification of the {who} is current",
                f"Is the {who} certified to {name}?", f"{name}-Zertifizierung vorhanden?", "status")
            meaning["selector"]["inherit_product_facts"] = False          # a company or site holds it, never a product
            meanings[key] = meaning
    return meanings


def shared_vocabulary() -> dict:
    return json.loads(VOCABULARY.read_text(encoding="utf-8"))


def fact_labels() -> dict[str, str]:
    """A readable name for every kind of fact, as the source documents print it."""
    labels = {"person.name": "Name", "person.function": "Position", "person.email": "E-mail", "person.phone": "Phone"}
    for meaning in all_meanings(shared_vocabulary()).values():
        if "value_transform" not in meaning:
            labels.setdefault(meaning["selector"]["predicate"], meaning["label"])
    return labels


def all_meanings(vocabulary: dict) -> dict:
    contacts = {}
    for role_id, role in vocabulary["employee_roles"].items():
        contacts |= role_intents(role_id, role["name"], role["aliases"])
    return {**written_meanings(), **allergen_meanings(),
            **certificate_status_meanings(vocabulary["certificates"]), **contacts}
