"""The demo's invented facts, grouped by the source document that supports them.

Every group becomes one section of its source document, so each fact can really be
looked up in the file it cites. Telephone numbers come from ranges reserved for
fiction where a country has one (Germany +49 30 23125, USA 555-01xx); the others
are visibly impossible.
"""

from typing import NamedTuple

from scripts.demo_company.catalog import COMPANY, DOMAIN
from scripts.demo_company.meanings import ALLERGENS
from scripts.demo_company.values import Amount, Text


class FactGroup(NamedTuple):
    """Facts about one subject, all from one source document."""
    source: str
    kind: str                # entity, site, product or person
    subject: str
    owner: str               # who is responsible for keeping them right
    values: dict
    sensitivity: str = "internal"


GERMANY = FactGroup("company_profile", "entity", "germany_gmbh", "commercial", {
    "organization.legal_name": f"{COMPANY} GmbH",
    "organization.address.full": Text("Musterstraße 1, 12345 Musterstadt, Germany", "Musterstraße 1, 12345 Musterstadt, Deutschland"),
    "organization.address.street": "Musterstraße 1",
    "organization.address.postal_code": "12345",
    "organization.address.city": "Musterstadt",
    "organization.address.country": Text("Germany", "Deutschland"),
    "organization.phone": "+49 30 23125 100",
    "organization.fax": "+49 30 23125 109",
    "organization.email.general": f"info@{DOMAIN}",
    "organization.website": f"www.{DOMAIN}",
    "organization.tax.vat_id": "DE000000000",
    "organization.registration.number": "HRB 00000, Amtsgericht Musterstadt",
    "organization.customs.eori_number": "DE0000000",
    "organization.legal_representative": "Erika Mustermann",
    "organization.business_role": Text("Importer and trader of green coffee", "Importeur und Händler von Rohkaffee"),
    "organization.activity.import": True,
    "organization.activity.trading": True,
    "organization.activity.distributor": True,
    "organization.product_portfolio": ["Organic Green Coffee Colombia", "Organic Green Coffee Peru", "Green Coffee Brazil Natural"],
    "commercial.customer_base": Text("Coffee roasters and organic wholesalers", "Kaffeeröstereien und Bio-Großhändler"),
    "commercial.sales_regions": Text("Germany, Austria, the Netherlands and the United Kingdom",
                                     "Deutschland, Österreich, Niederlande und Vereinigtes Königreich"),
    "commercial.payment.currency": "EUR",
    "commercial.payment.terms": Text("30 days net", "30 Tage netto"),
    "commercial.shipment.incoterm": "DAP",
    "organization.invoicing.recipient_email": f"invoices@{DOMAIN}",
    "insurance.product_and_public_liability.active": True,
    "insurance.product_liability.coverage_limit": Amount(4000000, "EUR", "EUR 4,000,000", "4.000.000 EUR"),
    "questionnaire.completion.place": "Musterstadt",
    "contact.emergency.availability": Text("Day and night, every day", "Tag und Nacht, jeden Tag"),
    "certification.organic.control_numbers": "XX-ÖKO-000",
    "allergen.facility.present.yes_no": False,
    "sustainability.eudr.due_diligence": True,
})

USA = FactGroup("company_profile", "entity", "usa_llc", "commercial", {
    "organization.legal_name": f"{COMPANY} USA LLC",
    "organization.address.full": "1 Sample Street, Sampletown, NY 00000, USA",
    "organization.address.street": "1 Sample Street",
    "organization.address.postal_code": "00000",
    "organization.address.city": "Sampletown",
    "organization.address.country": "USA",
    "organization.phone": "+1 202-555-0143",
    "organization.email.general": f"usa@{DOMAIN}",
    "organization.website": f"www.{DOMAIN}",
    "organization.business_role": Text("Trader of green coffee", "Händler von Rohkaffee"),
    "organization.activity.trading": True,
    "organization.product_portfolio": ["Organic Green Coffee Colombia"],
    "commercial.payment.currency": "USD",
    "questionnaire.completion.place": "Sampletown",
})

# Restricted facts exist so that the demo can show bank questions staying manual.
BANK = FactGroup("bank_details", "entity", "germany_gmbh", "finance", {
    "finance.bank.name": "Musterbank",
    "finance.bank.iban": "DE00 0000 0000 0000 0000 00",
    "finance.bank.bic": "XXXXDE00XXX",
}, "restricted")

COLOMBIA = FactGroup("company_profile", "entity", "colombia_sas", "management", {
    "organization.legal_name": f"{COMPANY} Colombia S.A.S.",
    "organization.address.full": Text("Calle Ejemplo 10, Huila, Colombia", "Calle Ejemplo 10, Huila, Kolumbien"),
    "organization.activity.manufacturer": True,
    "organization.description": Text(
        "Buys washed parchment coffee from contracted smallholders, then hulls, sorts and bags it in two dry mills.",
        "Kauft gewaschenen Pergamentkaffee von Vertragsbauern und schält, sortiert und verpackt ihn in zwei Trockenmühlen."),
    "organization.employee_count": Amount(64, "employees", "64 employees", "64 Mitarbeitende"),
    "organization.smallholder_farmers": Amount(420, "farmers", "420 farmers", "420 Bauern"),
    "organization.organic_products.produced": True,
})
PERU = FactGroup("company_profile", "entity", "peru_sac", "management", {
    "organization.legal_name": f"{COMPANY} Perú S.A.C.",
    "organization.address.full": "Avenida Modelo 20, Cajamarca, Peru",
    "organization.activity.manufacturer": True,
    "organization.description": Text(
        "Buys washed parchment coffee from contracted smallholders, then hulls, sorts and bags it in one dry mill.",
        "Kauft gewaschenen Pergamentkaffee von Vertragsbauern und schält, sortiert und verpackt ihn in einer Trockenmühle."),
    "organization.employee_count": Amount(27, "employees", "27 employees", "27 Mitarbeitende"),
    "organization.smallholder_farmers": Amount(180, "farmers", "180 farmers", "180 Bauern"),
    "organization.organic_products.produced": True,
})
BRAZIL = FactGroup("brazil_partner_declaration", "entity", "brazil_partner", "commercial", {
    "organization.legal_name": "Fazenda Exemplo Ltda.",
    "organization.address.full": Text("Estrada Exemplo 30, Minas Gerais, Brazil", "Estrada Exemplo 30, Minas Gerais, Brasilien"),
    "organization.activity.manufacturer": True,
    "organization.organic_products.produced": False,
    "food_safety.haccp.implemented": True,
    "traceability.system.available": True,
    "production.gmo_products.processed": False,
    "employment.forced_labour.prohibited": True,
    "employment.child_labour.none": True,
    "sustainability.eudr.plots_geolocated": True,
    "sustainability.eudr.deforestation_free": True,
})

# What both mills of the group do the same way. Each company's own manual states it.
SHARED_QUALITY = {
    "food_safety.haccp.implemented": True,
    "food_safety.haccp.codex_alimentarius": True,
    "food_safety.ccp.list_available": True,
    "food_safety.haccp.oprp_ccp_steps": Text("CCP 1: metal detection of the bagged coffee", "CCP 1: Metalldetektion des verpackten Kaffees"),
    "food_safety.haccp.review_frequency": Text("Once a year and after every process change", "Einmal jährlich und nach jeder Prozessänderung"),
    "production.gmo_products.processed": False,
    "production.irradiated_food.handled": False,
    "food_safety.training.program": True,
    "quality.qms.available": True,
    "quality.qms.review_frequency": Text("Once a year", "Einmal jährlich"),
    "quality.manual.documented": True,
    "quality.crisis_management.procedure": True,
    "quality.gmp.compliant": True,
    "quality.food_fraud.vulnerability_assessment": True,
    "quality.food_fraud.event_occurred": False,
    "quality.batch_release.procedure": Text(
        "The quality manager releases a batch after the moisture, defect and cupping results are approved.",
        "Die Qualitätsleitung gibt eine Charge frei, wenn Feuchte, Defekte und Verkostung in Ordnung sind."),
    "quality.records.retention_period": Text("5 years", "5 Jahre"),
    "quality.audit.customer_consent": True,
    "quality.internal_audits.performed": True,
    "quality.recall.event_occurred": False,
    "customer_notification.recall_within_four_hours": True,
    "quality.complaints.procedure": True,
    "quality.complaints.description": Text(
        "Every complaint is recorded, checked against the retained sample and answered within 5 working days.",
        "Jede Reklamation wird erfasst, mit dem Rückstellmuster verglichen und binnen 5 Arbeitstagen beantwortet."),
    "quality.nonconforming_products.procedure": True,
    "supplier_management.approval_procedure": True,
    "supplier_management.approval_description": Text(
        "Farmers are visited, sign the supply contract and are inspected once a year.",
        "Bauern werden besucht, unterschreiben den Liefervertrag und werden einmal jährlich kontrolliert."),
    "traceability.system.available": True,
    "traceability.system.description": Text(
        "Every lot keeps its number from the farmer's delivery note to the shipping documents.",
        "Jede Partie behält ihre Nummer vom Lieferschein des Bauern bis zu den Versandpapieren."),
    "customer_notification.product_changes": True,
    "customer_notification.certification_changes": True,
    "quality.raw_material.control_procedure": Text(
        "Every delivery is checked for moisture, smell, defects and foreign matter.",
        "Jede Anlieferung wird auf Feuchte, Geruch, Defekte und Fremdstoffe geprüft."),
    "quality.raw_material.approved_before_release": True,
    "quality.final_product.specifications_available": True,
    "laboratory.external.approved": True,
    "laboratory.external.iso_17025_accredited": True,
    "laboratory.in_house_available": True,
    "testing.heavy_metals.analysed": True,
    "hygiene.cleaning.documented": True,
    "hygiene.potable_water.documented": True,
    "hygiene.pest_control.documented": True,
    "hygiene.staff.requirements": True,
    "hygiene.protective_clothing.description": Text("Work coat, hair net and safety shoes", "Arbeitskittel, Haarnetz und Sicherheitsschuhe"),
    "hygiene.jewellery.policy": Text("Jewellery is not allowed in the production area.", "Schmuck ist in der Produktion nicht erlaubt."),
    "foreign_body.glass_hard_plastic_policy": True,
    "foreign_body.sieves_filters.used": True,
    "foreign_body.metal_detector.checked_and_calibrated": True,
    "facility.maintenance.plan": True,
    "facility.calibration.program": True,
    "storage.off_floor": True,
    "storage.quarantine_area": True,
    "logistics.storage.own": True,
    "logistics.transport.food_safety_requirements": True,
    "logistics.preloading_checks": Text(
        "The container is checked for cleanliness, smell, moisture and damage.",
        "Der Container wird auf Sauberkeit, Geruch, Feuchtigkeit und Schäden geprüft."),
    "allergen.management.plan": True,
    "regulatory.products.eu_2023_915_compliant": True,
    "regulatory.pesticide_legislation.compliant": True,
}
COLOMBIA_QUALITY = FactGroup("quality_manual_colombia", "entity", "colombia_sas", "quality", {
    **SHARED_QUALITY,
    "food_safety.haccp.team": Text("Quality manager, production manager and maintenance lead", "Qualitätsleitung, Produktionsleitung und Technikleitung"),
    "food_safety.training.frequency": Text("Twice a year", "Zweimal jährlich"),
    "quality.internal_audits.frequency": Text("Every six months", "Alle sechs Monate"),
    "quality.recall.test_frequency": Text("Once a year", "Einmal jährlich"),
    "traceability.batch_coding.description": Text("CO, year, mill letter and a four-digit lot number, for example CO26-H-0001",
                                                  "CO, Jahr, Mühlenbuchstabe und vierstellige Partienummer, zum Beispiel CO26-H-0001"),
    "traceability.test.frequency": Text("Twice a year", "Zweimal jährlich"),
    "traceability.information_response_time": Amount(4, "hours", "4 hours", "4 Stunden"),
    "receiving.sampling_procedure": Text("One sample from every tenth bag, at least 300 g per lot",
                                         "Eine Probe aus jedem zehnten Sack, mindestens 300 g pro Partie"),
    "quality.retained_samples.retention": Text("18 months", "18 Monate"),
    "laboratory.external.name": "Laboratorio Ejemplo",
    "testing.analysis_frequency": Text("Every export lot", "Jede Exportpartie"),
    "hygiene.cleaning.responsibility": Text("Trained staff of the mill", "Geschultes Personal der Mühle"),
    "hygiene.rinse_water.analysis_frequency": Text("Once a year", "Einmal jährlich"),
    "hygiene.pest_control.provider": "Control Ejemplo",
    "hygiene.pest_control.frequency": Text("Monthly", "Monatlich"),
    "foreign_body.measures.description": Text("Sieves, destoner, magnets, optical sorting and metal detection",
                                              "Siebe, Steinausleser, Magnete, optische Sortierung und Metalldetektion"),
    "foreign_body.magnets.all_lines": True,
    "logistics.storage.humidity_controlled": True,
    "food_defense.site_security.description": Text("Fence, locked doors, visitor register and cameras",
                                                   "Zaun, verschlossene Türen, Besucherliste und Kameras"),
})
PERU_QUALITY = FactGroup("quality_manual_peru", "entity", "peru_sac", "quality", {
    **SHARED_QUALITY,
    "food_safety.haccp.team": Text("Quality manager and mill manager", "Qualitätsleitung und Mühlenleitung"),
    "food_safety.training.frequency": Text("Once a year", "Einmal jährlich"),
    "quality.internal_audits.frequency": Text("Once a year", "Einmal jährlich"),
    "quality.recall.test_frequency": Text("Once a year", "Einmal jährlich"),
    "traceability.batch_coding.description": Text("PE, year and a four-digit lot number, for example PE26-0001",
                                                  "PE, Jahr und vierstellige Partienummer, zum Beispiel PE26-0001"),
    "traceability.test.frequency": Text("Once a year", "Einmal jährlich"),
    "traceability.information_response_time": Amount(24, "hours", "24 hours", "24 Stunden"),
    "receiving.sampling_procedure": Text("One sample from every bag", "Eine Probe aus jedem Sack"),
    "quality.retained_samples.retention": Text("12 months", "12 Monate"),
    "laboratory.external.name": "Laboratorio Modelo",
    "testing.analysis_frequency": Text("Every export lot", "Jede Exportpartie"),
    "hygiene.cleaning.responsibility": Text("An external cleaning company", "Eine externe Reinigungsfirma"),
    "hygiene.pest_control.provider": "Control Modelo",
    "hygiene.pest_control.frequency": Text("Every two weeks", "Alle zwei Wochen"),
    "foreign_body.measures.description": Text("Sieves, destoner, hand sorting and metal detection",
                                              "Siebe, Steinausleser, Handverlesung und Metalldetektion"),
    "foreign_body.magnets.all_lines": False,
    "logistics.storage.humidity_controlled": False,
})

SHARED_CONDUCT = {
    "environment.policy.documented": True,
    "environment.legislation.compliant": True,
    "environment.climate.initiatives_description": Text("Solar dryers and shade trees on the contracted farms",
                                                        "Solartrockner und Schattenbäume auf den Vertragshöfen"),
    "waste.disposal": Text("Coffee husks are used as fuel or compost; other waste goes to a licensed company.",
                           "Kaffeeschalen werden als Brennstoff oder Kompost genutzt; übrige Abfälle entsorgt eine zugelassene Firma."),
    "employment.forced_labour.prohibited": True,
    "employment.child_labour.none": True,
    "employment.minimum_age.policy": True,
    "employment.equal_opportunity.policy": True,
    "employment.code_of_conduct.established": True,
    "employment.ilo_core_labour_standards.observed": True,
    "ethics.anti_bribery.policy": True,
    "organic.internal_control_system.active": True,
    "sustainability.eudr.plots_geolocated": True,
    "sustainability.eudr.deforestation_free": True,
}
# Sedex membership is stated for Colombia only: for Peru the question must stay blank.
COLOMBIA_CONDUCT = FactGroup("code_of_conduct", "entity", "colombia_sas", "management", {**SHARED_CONDUCT, "ethics.sedex.member": False})
PERU_CONDUCT = FactGroup("code_of_conduct", "entity", "peru_sac", "management", SHARED_CONDUCT)
COLOMBIA_ALLERGENS = FactGroup("allergen_declaration", "entity", "colombia_sas", "quality", {"allergen.written_statement.available": True})
PERU_ALLERGENS = FactGroup("allergen_declaration", "entity", "peru_sac", "quality", {"allergen.written_statement.available": True})

# The general Colombian location has a country but no opening year: each mill has its own.
SITES = [
    FactGroup("company_profile", "site", "colombia_general", "management", {
        "organization.address.country": Text("Colombia", "Kolumbien")}),
    FactGroup("company_profile", "site", "huila_mill", "management", {
        "organization.address.country": Text("Colombia", "Kolumbien"), "facility.name": "Huila dry mill",
        "facility.address.full": Text("Calle Ejemplo 10, Huila, Colombia", "Calle Ejemplo 10, Huila, Kolumbien"),
        "facility.established_year": 2009}),
    FactGroup("company_profile", "site", "narino_mill", "management", {
        "organization.address.country": Text("Colombia", "Kolumbien"), "facility.name": "Nariño dry mill",
        "facility.address.full": Text("Carrera Ejemplo 5, Nariño, Colombia", "Carrera Ejemplo 5, Nariño, Kolumbien"),
        "facility.established_year": 2017}),
    FactGroup("company_profile", "site", "cajamarca_mill", "management", {
        "organization.address.country": "Peru", "facility.name": "Cajamarca dry mill",
        "facility.address.full": "Avenida Modelo 20, Cajamarca, Peru",
        "facility.established_year": 2014}),
    FactGroup("warehouse_sheet", "site", "musterlager", "commercial", {
        "logistics.collection_address": Text("Musterlager, Lagerweg 2, 12345 Musterstadt, Germany", "Musterlager, Lagerweg 2, 12345 Musterstadt, Deutschland"),
        "logistics.collection_hours": Text("Monday to Friday, 8:00 to 15:00", "Montag bis Freitag, 8:00 bis 15:00 Uhr"),
        "logistics.pallet_type": Text("Euro pallets", "Europaletten"),
        "logistics.maximum_pallet_height": Amount(180, "cm", "180 cm", "180 cm"),
        "logistics.pallet_exchange": True}),
]

GREEN_COFFEE = {
    "product.botanical_name": "Coffea arabica L.",
    "product.customs_code": "0901 11 00",
    "product.intended_use": Text("For roasting; not for direct consumption", "Zum Rösten; nicht zum direkten Verzehr"),
    "product.ingredients": Text("100 % green coffee", "100 % Rohkaffee"),
    "product.processing_aids.used": False,
    "product.claim.preservatives": False,
    "product.claim.gmo_free": True,
    "product.claim.not_irradiated": True,
    "product.claim.nanoparticle_free": True,
    "product.claim.vegan": True,
    "product.claim.vegetarian": True,
    "product.claim.gluten_free": True,
    "product.claim.lactose_free": True,
    "product.ready_to_eat": False,
    "product.storage.conditions": Text("Cool, dry and dark, at 15 to 22 °C and 50 to 60 % humidity",
                                       "Kühl, trocken und dunkel, bei 15 bis 22 °C und 50 bis 60 % Luftfeuchte"),
    "product.contaminants.mycotoxin_limits": Text("Ochratoxin A: max. 3 µg/kg (internal limit)", "Ochratoxin A: max. 3 µg/kg (interner Grenzwert)"),
    "product.foreign_body.metal_detection": True,
}
ORGANIC = {
    **GREEN_COFFEE,
    "product.claim.organic": True,
    "product.process.method": Text("Washed, sun-dried, hulled, sorted and bagged", "Gewaschen, sonnengetrocknet, geschält, sortiert und verpackt"),
    "product.shelf_life.from_production": Amount(18, "months", "18 months", "18 Monate"),
    "product.shelf_life.minimum_remaining": Amount(9, "months", "9 months", "9 Monate"),
    "product.physical.water_activity": "0.50 - 0.60 aw",
    "product.packaging.primary_material": Text("Food-grade polyethylene liner", "Lebensmittelechter Polyethylen-Innensack"),
    "product.contaminants.heavy_metal_limits": Text("Lead: max. 0.1 mg/kg; cadmium: max. 0.05 mg/kg (internal limits)",
                                                    "Blei: max. 0,1 mg/kg; Cadmium: max. 0,05 mg/kg (interne Grenzwerte)"),
    "product.sensory.odour": Text("Clean and fresh, no foreign smell", "Sauber und frisch, kein Fremdgeruch"),
}
PRODUCTS = [
    FactGroup("specification_colombia", "product", "organic_colombia", "quality", {
        **ORGANIC,
        "product.name": "Organic Green Coffee Colombia",
        "product.description": Text("Washed organic Arabica from Colombian smallholders", "Gewaschener Bio-Arabica von kolumbianischen Kleinbauern"),
        "product.origin.country": Text("Colombia", "Kolumbien"),
        "product.origin.region": Text("Huila and Nariño", "Huila und Nariño"),
        "product.variety": "Castillo, Caturra, Colombia",
        "product.growing_altitude": Text("1,500 to 1,900 m", "1.500 bis 1.900 m"),
        "product.harvest_period": Text("October to January", "Oktober bis Januar"),
        "product.packaging.net_weight": "35 kg",
        "product.packaging.description": Text("35 kg jute bag with polyethylene liner, 20 bags per pallet",
                                              "35-kg-Jutesack mit Polyethylen-Innensack, 20 Säcke pro Palette"),
        "product.physical.moisture": "10.0 - 12.0 %",
        "product.quality.cup_score": Text("At least 84 points", "Mindestens 84 Punkte"),
        "product.sensory.appearance": Text("Blue-green, even beans", "Blaugrüne, gleichmäßige Bohnen"),
        "product.sensory.taste": Text("Caramel, red apple, mild acidity", "Karamell, roter Apfel, milde Säure")}),
    # The grades inherit everything else from the parent product.
    FactGroup("specification_colombia", "product", "organic_colombia_excelso", "quality", {
        "product.name": "Organic Green Coffee Colombia - Excelso EP",
        "product.grade_description": Text("Excelso EP, screen 15 and above", "Excelso EP, Siebgröße 15 und größer"),
        "product.quality.defect_tolerances": Text("Max. 12 defects per 300 g", "Max. 12 Defekte pro 300 g")}),
    FactGroup("specification_colombia", "product", "organic_colombia_supremo", "quality", {
        "product.name": "Organic Green Coffee Colombia - Supremo 17/18",
        "product.grade_description": Text("Supremo, screen 17/18", "Supremo, Siebgröße 17/18"),
        "product.quality.defect_tolerances": Text("Max. 8 defects per 300 g", "Max. 8 Defekte pro 300 g")}),
    FactGroup("specification_peru", "product", "organic_peru", "quality", {
        **ORGANIC,
        "product.name": "Organic Green Coffee Peru",
        "product.description": Text("Washed organic Arabica from Peruvian smallholders", "Gewaschener Bio-Arabica von peruanischen Kleinbauern"),
        "product.origin.country": "Peru",
        "product.origin.region": "Cajamarca",
        "product.variety": "Typica, Bourbon, Caturra",
        "product.growing_altitude": Text("1,400 to 1,800 m", "1.400 bis 1.800 m"),
        "product.harvest_period": Text("May to September", "Mai bis September"),
        "product.grade_description": Text("Grade 1, screen 15 and above", "Grade 1, Siebgröße 15 und größer"),
        "product.packaging.net_weight": "69 kg",
        "product.packaging.description": Text("69 kg jute bag with polyethylene liner, 10 bags per pallet",
                                              "69-kg-Jutesack mit Polyethylen-Innensack, 10 Säcke pro Palette"),
        "product.physical.moisture": "10.5 - 12.0 %",
        "product.quality.defect_tolerances": Text("Max. 15 defects per 300 g", "Max. 15 Defekte pro 300 g"),
        "product.quality.cup_score": Text("At least 82 points", "Mindestens 82 Punkte"),
        "product.sensory.appearance": Text("Green, even beans", "Grüne, gleichmäßige Bohnen"),
        "product.sensory.taste": Text("Milk chocolate, nut, soft body", "Milchschokolade, Nuss, weicher Körper")}),
    # Bought from a partner farm: fewer facts are known, so more questions stay manual.
    FactGroup("specification_brazil", "product", "brazil_natural", "quality", {
        **GREEN_COFFEE,
        "product.claim.organic": False,
        "product.name": "Green Coffee Brazil Natural",
        "product.description": Text("Natural Arabica from a Brazilian partner farm", "Naturbelassen getrockneter Arabica von einem brasilianischen Partnerbetrieb"),
        "product.origin.country": Text("Brazil", "Brasilien"),
        "product.origin.region": "Minas Gerais",
        "product.grade_description": "NY 2, screen 16/18",
        "product.process.method": Text("Natural: dried in the cherry, hulled, sorted and bagged", "Natural: in der Kirsche getrocknet, geschält, sortiert und verpackt"),
        "product.shelf_life.from_production": Amount(12, "months", "12 months", "12 Monate"),
        "product.packaging.net_weight": "60 kg",
        "product.physical.moisture": "11.0 - 12.5 %",
        "product.sensory.taste": Text("Dark chocolate, hazelnut, low acidity", "Zartbitterschokolade, Haselnuss, wenig Säure")}),
]

ALLERGEN_FREE = {f"product.allergen.{allergen}.contained": False for allergen in ALLERGENS}
NOT_ON_THE_LINE = {f"product.allergen.{allergen}.same_line": False for allergen in ALLERGENS}
PRODUCT_ALLERGENS = [
    FactGroup("allergen_declaration", "product", "organic_colombia", "quality", {
        "product.allergens.contains": Text("None", "Keine"), **ALLERGEN_FREE, **NOT_ON_THE_LINE}),
    FactGroup("allergen_declaration", "product", "organic_peru", "quality", {
        "product.allergens.contains": Text("None", "Keine"), **ALLERGEN_FREE, **NOT_ON_THE_LINE}),
    # The partner farm declared the product only, not its production line.
    FactGroup("allergen_declaration", "product", "brazil_natural", "quality", {
        "product.allergens.contains": Text("None", "Keine"), **ALLERGEN_FREE}),
]


def person(identifier: str, name: str, function: Text, phone: str) -> FactGroup:
    """One person has one name, position, e-mail and phone for all of their responsibilities."""
    return FactGroup("staff_directory_2026", "person", identifier, "management", {
        "person.name": name, "person.function": function, "person.phone": phone,
        "person.email": f"{identifier.replace('_', '.')}@{DOMAIN}"})


STAFF = [
    person("erika_mustermann", "Erika Mustermann", Text("Managing Director", "Geschäftsführerin"), "+49 30 23125 101"),
    person("max_mustermann", "Max Mustermann", Text("Quality Manager", "Leiter Qualität"), "+49 30 23125 102"),
    person("lena_beispiel", "Lena Beispiel", Text("Sales Manager", "Vertriebsleiterin"), "+49 30 23125 103"),
    person("jonas_beispiel", "Jonas Beispiel", Text("Logistics Coordinator", "Logistikkoordinator"), "+49 30 23125 104"),
    person("carlos_ejemplo", "Carlos Ejemplo", Text("Production Manager", "Produktionsleiter"), "+57 000 000 0001"),
    person("maria_ejemplo", "María Ejemplo", Text("Coffee Buyer", "Kaffee-Einkäuferin"), "+57 000 000 0002"),
    person("rosa_modelo", "Rosa Modelo", Text("Quality Manager Peru", "Leiterin Qualität Peru"), "+51 000 000 001"),
    person("sam_sample", "Sam Sample", Text("Sales Manager USA", "Vertriebsleitung USA"), "+1 202-555-0144"),
]

FACT_GROUPS = [GERMANY, USA, BANK, COLOMBIA, PERU, BRAZIL, COLOMBIA_QUALITY, PERU_QUALITY, COLOMBIA_CONDUCT,
               PERU_CONDUCT, COLOMBIA_ALLERGENS, PERU_ALLERGENS, *SITES, *PRODUCTS, *PRODUCT_ALLERGENS, *STAFF]
