"""Necessary evidence checks for explicit supplier declarations.

These checks never choose an answer, decompose a document into questions or
establish semantic support from keywords. They veto selected evidence that lacks
an explicitly requested framework, scope or qualification. Passing still requires
the existing factual, native and model-verification checks.
"""

import re

from questionnaire.semantics import normalized_words


_OBLIGATION = re.compile(
    r"\b(?:must|shall|required|confirm|necessary|need to|obliged|muss|müssen|bestätigen|erforderlich)\b")
_LEGAL = re.compile(r"\b(?:regulation|directive|verordnung|richtlinie|eu|ec)\b", re.I)
_REFERENCE = re.compile(r"(?<!\d)(\d{1,5})\s*[/_.]\s*(\d{1,5})(?!\d)")
_ILO = re.compile(r"\bilo\b|\binternational labo[u]?r org[ai]ni[sz]ation\b")
_SUBCONTRACTOR = re.compile(r"\b(?:subcontractors?|subunternehmer|nachunternehmer)\b")
_WEIGHING = re.compile(r"\b(?:weigh\w*|scales?|waagen?|w[äa]g\w*)\b")
_RECORDS = re.compile(r"\b(?:document\w*|records?|protokoll\w*|dokument\w*|aufzeichn\w*)\b")
_FREQUENCY = re.compile(r"\b(?:frequenc\w*|interval\w*|regular\w*|daily|weekly|monthly|annual\w*|"
                        r"h[äa]ufig\w*|regelm[äa][ßs]\w*|t[äa]glich|w[öo]chentlich|monatlich|j[äa]hrlich)\b")
_TRACEABILITY = re.compile(r"\b(?:traceability|tracking|r[üu]ckverfolg\w*)\b")
_ALLERGEN = re.compile(r"\ballergen\w*\b")
_ASSESSMENT = re.compile(r"\b(?:assessment|assessed|evaluate\w*|bewert\w*|beurteil\w*)\b")
_DECLARATION = re.compile(r"\b(?:specifications?|declar\w*|accompanying document|spezifikation\w*|deklar\w*)\b")
_LIMITATION = re.compile(r"\b(?:does not|do not|not) (?:prove|establish|cover|include)|"
                         r"\b(?:nicht belegt|nicht nachgewiesen|gilt nicht)\b")


def selected_answer_ids(origin):
    """Include independently sourced options, without changing their grouping."""
    identifiers = list(origin.knowledge_ids)
    for selection in getattr(origin, 'choice_selections', ()):
        identifiers.extend(selection.knowledge_ids)
    plan = getattr(origin, 'answer_plan', None)
    if plan is not None:
        for requirement in plan.requirements:
            identifiers.extend(requirement.knowledge_ids)
    return tuple(dict.fromkeys(identifiers))


def _references(text):
    # Dates use '-' in canonical records. A regulation's exact written pair is
    # retained; a newer/different number never silently substitutes for it.
    return {f'{int(first)}/{int(second)}' for first, second in _REFERENCE.findall(text)
            if len(first) == 4 or len(second) == 4}


def native_declaration_sources(origin, inventory):
    """Read a selected control's unambiguous merged declaration, without mapping.

    A two-row table with one full-width statement above a confirmation row has
    an explicit native governing statement. This only validates already selected
    controls; it never creates questions or groups response targets. Other table
    structures remain the model's interpretation task.
    """
    if inventory is None or inventory.format_name != 'DOCX':
        return ()
    positions = [dict(target.coordinates) for target in inventory.targets if target.target_id in origin.target_ids]
    tables = {position.get('table_index') for position in positions}
    if len(tables) != 1 or None in tables:
        return ()
    table = next(iter(tables))
    cells = [source for source in inventory.sources
             if dict(source.coordinates).get('table_index') == table
             and 'cell_paragraph_index' not in dict(source.coordinates) and not source.hidden]
    rows = sorted({dict(source.coordinates)['row_index'] for source in cells})
    if len(rows) != 2 or any(position.get('row_index') != rows[-1] for position in positions):
        return ()
    width = max(dict(source.coordinates)['cell_index'] + source.column_span for source in cells)
    statements = [source for source in cells if dict(source.coordinates)['row_index'] == rows[0]
                  and dict(source.coordinates)['cell_index'] == 0 and source.column_span == width
                  and source.text.strip()]
    confirmation = any(normalized_words(source.text) in {'confirm', 'confirmation', 'bestätigen', 'bestätigung'}
                       for source in cells if dict(source.coordinates)['row_index'] == rows[-1])
    return tuple(statements) if len(statements) == 1 and confirmation else ()


# Business activity options and the words that name them, most specific first:
# "Auftragsproduzent / contract manufacturer" is not ordinary manufacturing.
_ACTIVITIES = (
    ('contract_manufacturing', ('contract manufacturer', 'contract manufacturing', 'auftragsproduzent',
                                'auftragsfertigung', 'lohnhersteller', 'lohnverarbeitung', 'processing service',
                                'private label for others')),
    ('producer_organisation', ('producer community', 'producer organisation', 'producer organization',
                               'erzeuger organisation', 'erzeugerorganisation', 'erzeugergemeinschaft',
                               'cooperative', 'genossenschaft')),
    ('farming', ('farm', 'farmer', 'grower', 'landwirt', 'landwirtschaft', 'erzeuger')),
    ('export', ('export', 'exporter', 'exporting', 'ausfuhr', 'exporteur')),
    ('import', ('import', 'importer', 'importing', 'einfuhr', 'importeur')),
    ('manufacturing', ('manufacturing', 'manufacturer', 'production', 'producer', 'herstellung',
                       'hersteller', 'produktion')),
    # After manufacturing, so a joined "processing / production" option keeps
    # needing the manufacturing fact as before.
    ('processing', ('processing', 'processor', 'verarbeitung', 'verarbeiter')),
    ('refining', ('refining', 'refiner', 'raffination', 'raffinerie')),
    ('retail', ('retail', 'retailer', 'einzelhandel')),
    ('wholesale', ('wholesale', 'wholesaler', 'grosshandel', 'großhandel')),
    ('distribution', ('distribution', 'distributor', 'vertrieb')),
    ('trading', ('trader', 'trading', 'trade', 'händler', 'handel')),
    ('agency', ('agency', 'agent', 'broker', 'agentur', 'makler')),
)


def _option_activity(label):
    """The activity an option names, from any of its (bilingual) words."""
    for name, phrases in _ACTIVITIES:
        if any(re.search(r'(?<!\w)' + re.escape(phrase) + r'(?!\w)', label) for phrase in phrases):
            return name
    return None


def _missing_activity_evidence(document_field, origin, candidates, facts):
    """Distinct positive business options need their own atomic activity facts.

    Distribution does not entail cross-border trade, manufacturing or a
    producer community. Only inspect options already selected by the model;
    never select replacements. In a list of business activities, a selected
    option this check cannot identify also needs proof, so it stays manual.
    """
    if not document_field.options or not getattr(origin, 'choice_selections', ()):
        return ()
    labels = {target: normalized_words(option.label) for target, option in
              zip(origin.target_ids, document_field.options, strict=True)}
    kinds = {target: _option_activity(label) for target, label in labels.items()}
    activity_list = sum(kind is not None for kind in kinds.values()) >= 2
    phrases = dict(_ACTIVITIES)
    missing = []
    for selection in getattr(origin, 'choice_selections', ()):
        if selection.target_id not in labels:
            continue
        activity = kinds[selection.target_id]
        if activity is None:
            if activity_list:
                missing.append('business_activity:unrecognised_option')
            continue
        established = set()
        for identifier in selection.knowledge_ids:
            candidate = candidates.get(identifier)
            if candidate is None or candidate.response_type != 'boolean':
                continue
            for fact_id in candidate.component_fact_ids or [candidate.fact_id]:
                predicate = facts.get(fact_id, {}).get('predicate', '')
                if predicate.startswith('organization.activity.'):
                    established.add(_option_activity(normalized_words(
                        predicate.removeprefix('organization.activity.').replace('_', ' '))))
        if activity not in established:
            missing.append('business_activity:' + activity)
    return tuple(dict.fromkeys(missing))


def missing_claim_evidence(document_field, origin, candidates, company_context, inventory=None):
    """Return missing necessary qualifications; never grant answer approval.

    Use actual fact predicates/notes and non-boolean source values. Intent labels,
    questionnaire examples and the model's declared meaning are not new evidence.
    The full document remains the model's context; this is a local safety veto.
    """
    identifiers = selected_answer_ids(origin)
    selected = [candidates[identifier] for identifier in identifiers if identifier in candidates]
    facts = company_context.get('fact_context', {})
    activity_gaps = _missing_activity_evidence(document_field, origin, candidates, facts)
    if not any(candidate.response_type == 'boolean' for candidate in selected):
        return activity_gaps
    declarations = native_declaration_sources(origin, inventory)
    text = ' '.join(source.text for source in declarations) if declarations else document_field.label
    words = normalized_words(text)
    claims = []
    for candidate in selected:
        for identifier in candidate.component_fact_ids or [candidate.fact_id]:
            fact = facts.get(identifier, {})
            notes = fact.get('notes') or ''
            # A warning mentioning a missing qualification cannot itself
            # supply that qualification. Its full text stays in inspection.
            if _LIMITATION.search(normalized_words(notes)):
                notes = ''
            claim = ' '.join((fact.get('predicate', ''), notes,
                              candidate.value if candidate.response_type != 'boolean' else ''))
            claims.append(claim)
    claim_words = [normalized_words(claim.replace('_', ' ')) for claim in claims]
    missing = list(activity_gaps)
    if _LEGAL.search(text):
        established = set().union(*(_references(claim) for claim in claims)) if claims else set()
        missing.extend('regulation:' + reference for reference in sorted(_references(text) - established))
    if _ILO.search(words) and not any(_ILO.search(claim) and re.search(
            r'\b(?:standards?|compli\w*|core labo[u]?r|arbeitsnorm\w*)\b', claim) for claim in claim_words):
        missing.append('ilo_standards')
    if _SUBCONTRACTOR.search(words) and not any(_SUBCONTRACTOR.search(claim) for claim in claim_words):
        missing.append('subcontractor_scope')
    if not _OBLIGATION.search(words):
        return tuple(missing)

    def require(name, requested, supported):
        if requested and not any(supported(claim) for claim in claim_words):
            missing.append(name)

    if _WEIGHING.search(words):
        require('weighing_frequency', _FREQUENCY.search(words),
                lambda claim: _WEIGHING.search(claim) and _FREQUENCY.search(claim))
        require('weighing_records', _RECORDS.search(words),
                lambda claim: (_WEIGHING.search(claim) or 'calibration' in claim) and _RECORDS.search(claim))
        require('weighing_requirements', re.search(r'\b(?:normative|statutory|regulatory|normen)\b', words),
                lambda claim: _WEIGHING.search(claim) and re.search(r'\b(?:norm\w*|regulat\w*|statutory)\b', claim))
    if _TRACEABILITY.search(words):
        for name, pattern in (
                ('packaging', r'\b(?:packaging|pack|verpack\w*)\b'),
                ('ingredients', r'\b(?:ingredients?|zutaten?)\b'),
                ('raw_materials', r'\b(?:raw materials?|rohstoff\w*|rohwaren?)\b')):
            require('traceability_' + name, re.search(pattern, words),
                    lambda claim, pattern=pattern: _TRACEABILITY.search(claim) and re.search(pattern, claim))
        require('traceability_documentation', _RECORDS.search(words),
                lambda claim: _TRACEABILITY.search(claim) and _RECORDS.search(claim))
    if _ALLERGEN.search(words):
        require('allergen_assessment', _ASSESSMENT.search(words),
                lambda claim: _ALLERGEN.search(claim) and _ASSESSMENT.search(claim))
        require('allergen_declaration', _DECLARATION.search(words),
                lambda claim: _ALLERGEN.search(claim) and _DECLARATION.search(claim))
    require('accredited_testing', re.search(r'\baccredit\w*\b', words),
            lambda claim: re.search(r'\baccredit\w*\b', claim) and re.search(r'\b(?:lab\w*|test\w*|analys\w*)\b', claim))
    require('customer_notification', re.search(r'\b(?:notify|inform) (?:us|the customer)\b', words),
            lambda claim: re.search(r'\b(?:notif\w*|inform\w*)\b', claim) and re.search(r'\b(?:customer|client|buyer)\b', claim))
    loading = re.search(r'\b(?:loading|verladung|verladen)\b', words)
    inspection = re.search(r'\b(?:checks?|inspect\w*|pr[üu]f\w*|kontroll\w*)\b', words)
    if loading and inspection:
        def loading_claim(claim):
            return re.search(r'\b(?:loading|verladung|verladen)\b', claim)
        require('loading_inspection', True, lambda claim: loading_claim(claim) and re.search(
            r'\b(?:checks?|inspect\w*|pr[üu]f\w*|kontroll\w*)\b', claim))
        require('loading_records', _RECORDS.search(words),
                lambda claim: loading_claim(claim) and _RECORDS.search(claim))
        require('rodent_damage_inspection', re.search(r'\b(?:rodents?|nagetier\w*)\b', words),
                lambda claim: loading_claim(claim) and re.search(r'\b(?:rodents?|nagetier\w*)\b', claim))
    if re.search(r'\b(?:malicious|sabotage|terrorism|food defen[sc]e)\b', words):
        require('designated_responsibility', re.search(r'\b(?:designated person|person responsible)\b', words),
                lambda claim: re.search(r'\b(?:responsib\w*|designated person|assigned)\b', claim))
        require('risk_assessment', re.search(r'\brisk (?:analysis|assessment)\b', words),
                lambda claim: re.search(r'\brisk (?:analysis|assessment)\b', claim))
        require('control_plan', re.search(r'\bcontrol plan\b', words),
                lambda claim: re.search(r'\b(?:control plan|food defen[sc]e plan)\b', claim))
    return tuple(missing)


def physical_site_address_issue(document_field, origin, candidates, company_context):
    """A production or warehouse address must belong to this run's maker or factory.

    The company answers these questions with the manufacturer's own address (its P.O.
    Box included) or the factory's (developer decision, 2026-11-25). Another
    company's address, such as the responding sales office in Germany, never
    becomes the factory's.
    """
    words = normalized_words(document_field.label)
    if not (re.search(r'\b(?:production|manufactur\w*|warehouse|factory|produktions\w*|lager\w*|werk)\b', words)
            and re.search(r'\b(?:site|location|address|adress|standort|adresse|anschrift)\b', words)):
        return None
    selected = [candidates[identifier] for identifier in selected_answer_ids(origin) if identifier in candidates]
    if not selected or any(candidate.response_type == 'boolean' for candidate in selected):
        return None
    roles = company_context.get('run_context', {}).get('roles', {})
    site, maker = roles.get('production_site'), roles.get('manufacturer')
    if site is None and maker is None:
        return 'physical_site_address_not_established'
    facts = company_context.get('fact_context', {})
    for candidate in selected:
        for identifier in candidate.component_fact_ids or [candidate.fact_id]:
            claim = facts.get(identifier, {})
            of_site = site is not None and (claim.get('subject') == site
                                            or site['id'] in claim.get('scope', {}).get('sites', ()))
            if not of_site and (maker is None or claim.get('subject') != maker):
                return 'physical_site_address_not_established'
    return None


# Company identifiers that are easily confused. A question naming one of them
# can only be answered by a fact of that kind: a registration number is never
# a tax number, even when the requested one is missing from Knowledge.
_COMPANY_IDENTIFIERS = {
    'organization.tax.vat_id': re.compile(
        r'\b(?:vat|ust[- ]?id\w*|umsatzsteuer\w*|uid|tva|iva|dic|nip)\b'),
    'organization.tax.number': re.compile(
        r'\b(?:tax (?:identification )?(?:number|no|id)|steuernummer|steuer[- ]?nr|tax id)\b'),
    'organization.registration.number': re.compile(
        r'\b(?:registration (?:number|no)|register(?:ed)? number|commercial regist\w*|handelsregister\w*|'
        r'hrb|chamber of commerce|company number|registernummer)\b'),
}


def company_identifier_issue(document_field, origin, candidates, company_context):
    """Reject a selected identifier of a different kind than the one requested."""
    words = normalized_words(document_field.label)
    requested = {predicate for predicate, pattern in _COMPANY_IDENTIFIERS.items() if pattern.search(words)}
    if not requested:
        return None
    facts = company_context.get('fact_context', {})
    for identifier in selected_answer_ids(origin):
        candidate = candidates.get(identifier)
        if candidate is None:
            continue
        for fact_id in candidate.component_fact_ids or [candidate.fact_id]:
            predicate = facts.get(fact_id, {}).get('predicate')
            if predicate in _COMPANY_IDENTIFIERS and predicate not in requested:
                return 'company_identifier_mismatch'
    return None
