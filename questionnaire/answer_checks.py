"""Check explicit answer kinds and certificate identities without matching.

An exact catalog label such as ISO 22000 cannot be answered with a different
certificate or general recognition. Unfamiliar question wording remains the
model's interpretation task. These checks never substitute another answer.
"""

from dataclasses import dataclass
import re
from urllib.parse import urlsplit

from questionnaire.semantics import SALUTATION, normalized_words, requested_answer_kind
from models.interpretation import NativeTargetKind
from models.knowledge import certificate_alias_key
from questionnaire.model_references import column_context


@dataclass(frozen=True)
class AnswerReferenceIssue:
    reason: str
    target_ids: tuple[str, ...]
    allowed_knowledge_ids: tuple[str, ...]


def certificate_answer_issue(document_field, origin, knowledge, inventory=None):
    aliases = {certificate_alias_key(name): identifier
               for identifier, certificate in knowledge.certificates.items()
               for name in [certificate.display_name, *certificate.aliases]}
    acronyms = {}
    for identifier, certificate in knowledge.certificates.items():
        if re.fullmatch(r'[A-Z0-9 -]+', certificate.display_name):
            for acronym in re.findall(r'\b[A-Z]{3,}\b', certificate.display_name):
                acronyms.setdefault(certificate_alias_key(acronym), set()).add(identifier)
    for acronym, identifiers in acronyms.items():
        if len(identifiers) == 1 and acronym not in aliases:
            aliases[acronym] = next(iter(identifiers))
    candidates = {candidate.id: candidate for candidate in knowledge.candidates}
    selected = [candidates[identifier] for identifier in origin.knowledge_ids if identifier in candidates]
    normalized_label = certificate_alias_key(document_field.label)
    mentions_scheme = any(re.search(r'(?<!\w)' + re.escape(alias) + r'(?!\w)', normalized_label) for alias in aliases)
    named = [candidate for candidate in selected if candidate.certificate is not None]
    requested_schemes = {identifier for alias, identifier in aliases.items()
                         if re.search(r'(?<!\w)' + re.escape(alias) + r'(?!\w)', normalized_label)}
    if len(requested_schemes)==1 and any(candidate.certificate.certificate_id not in requested_schemes
                                        for candidate in named):
        allowed = tuple(sorted(candidate.id for candidate in candidates.values() if candidate.certificate is not None
                               and candidate.certificate.certificate_id in requested_schemes))
        return AnswerReferenceIssue('named_certificate_answer_conflict', origin.target_ids, allowed)
    recognitions = {identifier for alias, identifier in aliases.items()
                    if knowledge.certificates[identifier].kind == "recognition"
                    and re.search(r'(?<!\w)' + re.escape(alias) + r'(?!\w)', normalized_label)}
    if recognitions and selected and any(candidate.certificate is None
            or candidate.certificate.certificate_id not in recognitions for candidate in selected):
        return AnswerReferenceIssue('named_certificate_answer_conflict', origin.target_ids, ())
    # Certificates named only inside an example in brackets ("guarantee letter on file (e.g. CoA,
    # material certificates as kosher, halal)", a customer form) do not make the question a certificate question.
    if (re.search(r'\b(?:certificates?|certifications?|zertifikate?|zertifizierung(?:en)?)\b',
                  re.sub(r'\([^)]*\)', ' ', document_field.label.casefold()))
            and any(candidate.certificate is None and candidate.response_type == 'boolean'
                    and normalized_words(candidate.value) in {'yes', 'ja', 'true'}
                    for candidate in selected)):
        return AnswerReferenceIssue('certificate_status_not_established', origin.target_ids, ())
    # No ISO-9001 is not No quality certificates. A named negative proves only
    # that scheme, unless the question actually names it.
    if (not mentions_scheme and named and len(named) == len(selected)
            and all(not candidate.certificate.active for candidate in named)):
        return AnswerReferenceIssue('named_negative_does_not_establish_general_status', origin.target_ids, ())
    if inventory is not None and named:
        physical = {target.target_id: target for target in inventory.targets}
        rows = {(position['table_index'], position['row_index']) for identifier in origin.target_ids
                if identifier in physical and 'table_index' in (position := dict(physical[identifier].coordinates))}
        offered_schemes = {aliases[certificate_alias_key(target.label)] for target in inventory.targets
            if (position := dict(target.coordinates)).get('table_index') is not None
            and (position['table_index'], position['row_index']) in rows and target.label
            and certificate_alias_key(target.label) in aliases}
        if offered_schemes and any(candidate.certificate.active and candidate.certificate.certificate_id not in offered_schemes
                                   for candidate in named):
            return AnswerReferenceIssue('named_certificate_answer_conflict', origin.target_ids, ())
    checks = []
    label = re.sub(r"^\s*(?:\d+[.)]?\s+)+", "", document_field.label)
    requested = aliases.get(certificate_alias_key(label))
    unqualified = re.sub(r'\([^)]*\)', '', label).strip()
    if (not requested and unqualified != label and aliases.get(certificate_alias_key(unqualified))
            and origin.knowledge_ids):
        return AnswerReferenceIssue('qualified_certificate_identity_unresolved', origin.target_ids, ())
    if requested and origin.knowledge_ids:
        checks.append((requested, origin.knowledge_ids, origin.target_ids, False))
    options = {target: option.label for target, option in zip(origin.target_ids, document_field.options)}
    for selection in origin.choice_selections:
        requested = aliases.get(certificate_alias_key(options.get(selection.target_id, "")))
        if requested:
            checks.append((requested, selection.knowledge_ids, (selection.target_id,), True))
    for requested, identifiers, targets, positive_option in checks:
        allowed = {candidate.id for candidate in candidates.values()
                   if candidate.certificate is not None
                   and candidate.certificate.certificate_id == requested
                   and (not positive_option or candidate.certificate.active)}
        if not set(identifiers) <= allowed:
            return AnswerReferenceIssue("named_certificate_answer_conflict", targets, tuple(sorted(allowed)))
    return None


def _subject_identity_issue(request, selected, company_context):
    """Compare recorded subjects, not role labels or equal display values."""
    if not selected or request.subject_role not in {"respondent", "manufacturer", "signer"}:
        return None
    expected = company_context.get("run_context", {}).get("roles", {}).get(request.subject_role)
    if expected is None:
        return "requested_subject_role_unavailable"
    facts = company_context.get("fact_context", company_context.get("knowledge_base", {}).get("facts", {}))
    for candidate in selected:
        # A certificate resolved per product across the company's own factories
        # answers for the supplying company as a whole (see knowledge/base.py).
        if candidate.group_coverage and request.subject_role in {"respondent", "manufacturer"}:
            continue
        # The date of filling is a run value, not a fact about a subject. Forms ask
        # it of the signer ("Date") or of the responding company ("Date
        # completed"); both mean today's completion date. Other dates keep the
        # subject check.
        if (request.subject_role in {"signer", "respondent"} and request.kind == "date"
                and candidate.id == "questionnaire.signer.date"
                and candidate.fact_id == "runtime.completion_date" and candidate.response_type == "date"):
            continue
        for identifier in candidate.component_fact_ids or [candidate.fact_id]:
            subject = facts.get(identifier, {}).get("subject")
            if subject is None:
                return "requested_answer_subject_unavailable"
            if subject != expected:
                return "requested_subject_role_answer_conflict"
    return None


def literal_claim_issue(document_field, origin, candidates, company_context):
    """Hold explicit qualification/activity contradictions, without matching.

    Only atomic boolean predicates are checked. Unknown wording/predicates stay
    with the model; no source, location or replacement value is selected here.
    """
    words = normalized_words(document_field.label.split('?', 1)[0])
    facts = company_context.get("fact_context", {})
    def register_materials(text):
        vocabulary = {'glass': r'\b(?:glass|glas)\b', 'wood': r'\b(?:wood|wooden|holz)\b',
                      'plastic': r'\b(?:plastic|plastics|kunststoff|hartplastik)\b',
                      'metal': r'\b(?:metal|metals|metall)\b'}
        return {name for name, pattern in vocabulary.items() if re.search(pattern, text)}

    register_words = normalized_words(document_field.label)
    if re.search(r'\b(?:register|registers|verzeichnis|verzeichnisse)\b', register_words):
        requested = register_materials(register_words)
        established = set()
        for identifier in origin.knowledge_ids:
            candidate = candidates.get(identifier)
            if candidate is None or candidate.response_type != 'boolean' or normalized_words(candidate.value) not in {'yes', 'ja', 'true'}:
                continue
            for fact_id in candidate.component_fact_ids or [candidate.fact_id]:
                claim = facts.get(fact_id, {})
                predicate = normalized_words(claim.get('predicate', '').replace('_', ' '))
                if re.search(r'\bregister\b', predicate):
                    established.update(register_materials(predicate + ' ' + normalized_words(claim.get('notes', ''))))
        if established and not requested <= established:
            return 'literal_claim_qualifier_conflict'
    procedure = bool(re.search(r'\b(?:procedures?|verfahren|prozedur)\b', words))
    def procedure_objects(text):
        patterns = {"recall": r'\brecalls?\b', "crisis": r'\bcrisis\b',
                    "traceability": r'\btraceability\b', "complaint": r'\bcomplaints?\b',
                    "nonconforming": r'\bnonconforming products?\b'}
        return {name for name, pattern in patterns.items() if re.search(pattern, text)}

    objects = procedure_objects(words)
    for identifier in origin.knowledge_ids:
        candidate = candidates.get(identifier)
        if candidate is None or candidate.response_type != "boolean":
            continue
        for fact_id in candidate.component_fact_ids or [candidate.fact_id]:
            predicate = normalized_words(facts.get(fact_id, {}).get("predicate", "").replace('_', ' '))
            if (facts.get(fact_id, {}).get('predicate') == 'production.irradiated_food.handled'
                    and re.search(r'\b(?:irradiat\w*|ionizi\w*|ionisi\w*|bestrahl\w*)\b', words)
                    and not re.search(r'\b(?:handl\w*|process\w*|verarbeit\w*|umgang)\b', words)):
                # An input-handling status does not establish the treatment of
                # every supplied product, in either positive or negative form.
                return 'literal_claim_qualifier_conflict'
            if (re.search(r'\bchecked regularly\b', predicate)
                    and not re.search(r'\b(?:checks?|checked|checking|tests?|tested|testing|'
                                      r'monitor(?:ed|ing)?|verif(?:y|ied|ication)|audit(?:ed|ing|s)?|'
                                      r'pr[üu]f\w*|kontroll\w*)\b', words)):
                return "checking_does_not_establish_operation"
            for requested, opposite in (("internal", "external"), ("external", "internal"),
                    (r"accredit(?:ed|ation)", r"approv(?:ed|al)"),
                    (r"approv(?:ed|al)", r"accredit(?:ed|ation)")):
                if (re.search(r'\b' + requested + r'\b', words)
                        and not re.search(r'\b' + opposite + r'\b', words)
                        and re.search(r'\b' + opposite + r'\b', predicate)
                        and not re.search(r'\b' + requested + r'\b', predicate)):
                    return "literal_claim_qualifier_conflict"
            if procedure:
                if (re.search(r'\b(?:events?|occurred|incidents?|history)\b', predicate)
                        and not re.search(r'\bprocedures?\b', predicate)):
                    return "literal_procedure_claim_conflict"
                selected_objects = procedure_objects(predicate)
                if len(objects) == 1 and selected_objects and objects.isdisjoint(selected_objects):
                    return "literal_procedure_claim_conflict"
                if (len(objects) == 1 and not selected_objects
                        and re.search(r'\b(?:manual|management system)\b', predicate)
                        and not objects.intersection(procedure_objects(normalized_words(
                            facts.get(fact_id, {}).get("notes", ""))))):
                    return "literal_procedure_claim_conflict"
    return None


def requested_meaning_issue(origin, candidates, company_context, *, has_choices=False):
    """Check the AI's explicit request against registered fact meanings.

    No question keywords choose a topic, responsibility, fact or replacement.
    Unknown meanings stay with the model; an explicit contradiction is rejected.
    """
    request = origin.request
    if request is None:
        return None
    if request.answered_by == "customer":
        return "customer_review_is_manual"
    selected = [candidates[identifier] for identifier in origin.knowledge_ids if identifier in candidates]
    if request.contact_role:
        contact = company_context.get("current_contacts", {}).get(request.contact_role)
        if contact is None:
            return "requested_contact_role_unavailable"
        detail_ids = contact["detail_fact_ids"]
        fact_ids = set(detail_ids.values()) if isinstance(detail_ids, dict) else set(detail_ids)
        if any(candidate.id not in contact["answer_ids"]
               and not set(candidate.component_fact_ids or [candidate.fact_id]) <= fact_ids for candidate in selected):
            return "requested_contact_role_answer_conflict"
        detail_key = {"name": "name", "phone": "phone", "email": "email", "position": "function"}.get(request.kind)
        if isinstance(detail_ids, dict) and detail_key == "function" and "function" not in detail_ids:
            detail_key = "role"
        if isinstance(detail_ids, dict) and detail_key in detail_ids:
            if any(not set(candidate.component_fact_ids or [candidate.fact_id]) <= {detail_ids[detail_key]}
                   for candidate in selected):
                return "requested_contact_detail_answer_conflict"
    # Shared company contacts use their responsibility boundary above. A
    # signer must still be the selected person when both roles are supplied.
    if request.subject_role == "signer" or not request.contact_role:
        issue = _subject_identity_issue(request, selected, company_context)
        if issue is not None:
            return issue
    if has_choices:
        return None  # Each explicit option has its own grounded choice planner.
    if request.kind == "status" and any(candidate.response_type != "boolean" for candidate in selected):
        return "requested_status_answer_conflict"
    if request.kind not in {"status", "other"} and any(candidate.response_type == "boolean" for candidate in selected):
        return "requested_detail_but_boolean_fact"
    return None


def requested_topic_issue(origin, candidates, company_context):
    """Topic categories are a hint, not proof that a compound answer is false."""
    request = origin.request
    if request and request.topic in company_context.get("topic_vocabulary", {}):
        if any(candidate.semantics is not None and candidate.semantics.topic != request.topic
               for identifier in origin.knowledge_ids if (candidate := candidates.get(identifier)) is not None):
            return "requested_topic_answer_conflict"
    return None


def requested_list_issue(document_field, origin, candidates):
    """An explicit item list needs more than a generic procedure description."""
    words = normalized_words(document_field.label)
    explicit = (re.search(r'^(?:\d+ )*(?:please )?(?:list|enumerate|which|auflisten|nennen|welche)\b', words)
                or re.search(r'\b(?:what|which) (?:parameters|tests|analyses|measures|controls|hazards)\b', words))
    if not explicit:
        return None
    for identifier in origin.knowledge_ids:
        candidate = candidates.get(identifier)
        if candidate is not None and candidate.semantics is not None and candidate.semantics.answer_kind == "description":
            return "requested_list_detail_not_established"
    return None


def boolean_polarity_issue(document_field, origin, candidates):
    """Hold a negative claim paired with No rather than silently invert it.

    A false activity fact and agreement with its absence are different meanings.
    This cannot prove an inverse answer or pick an option. Keep the source value
    separately inspectable; a negative phrase in a later follow-up is unrelated.
    """
    words = normalized_words(document_field.label.split('?', 1)[0])
    if not re.search(r'\b(?:not|never|without|free of|nicht|ohne|frei von)\b|^no\b', words):
        return None
    if any(candidate is not None and candidate.response_type == 'boolean'
           and normalized_words(candidate.value) in {'no', 'nein', 'false'}
           for candidate in (candidates.get(identifier) for identifier in origin.knowledge_ids)):
        return 'negative_statement_polarity_needs_review'
    return None


# A question that itself speaks of absence ("free of", "not", "without").
_ABSENCE_WORDS = r'\b(?:not|no|never|without|free|frei|nicht|ohne|kein\w*)\b'
# "Supplied according to Regulation 1829/2003?" asks about compliance, not presence.
_COMPLIANCE_WORDS = r'\b(?:compl\w*|accordance|according|conform\w*|legislation|regulation)\b'
# A Knowledge claim that states an absence: "GMO free", "contains no", "not treated".
_ABSENCE_CLAIM = (r'\b(?:free|frei)\b|\bcontains? no\b|\bnot (?:treated|irradiated|produced|used|contain\w*)\b'
                  r'|\bwithout\b|\bkein\w*\b')


def positive_question_absence_claim_issue(document_field, origin, candidates):
    """An absence claim cannot directly answer a question about presence.

    "Product contains no nanoparticles: Yes" must not tick Yes on "Do you use
    nanomaterials?". The reversed meaning needs its own inverted intent (as
    for GMO and nanomaterials); without one the answer stays for review.
    """
    question = normalized_words(document_field.label.split('?', 1)[0])
    if re.search(_ABSENCE_WORDS, question) or re.search(_COMPLIANCE_WORDS, question):
        return None  # It asks about absence, or about meeting a rule, not about presence.
    for identifier in origin.knowledge_ids:
        candidate = candidates.get(identifier)
        if (candidate is not None and candidate.response_type == 'boolean'
                and re.search(_ABSENCE_CLAIM, normalized_words(candidate.label))):
            return 'absence_claim_answers_presence_question'
    return None


_LAST_NAME_WORDS = re.compile(r'\b(?:nachname|familienname|surname|last\s+name|family\s+name|nom\s+de\s+famille)\b',
                               re.IGNORECASE)
_FIRST_NAME_WORDS = re.compile(r'\b(?:vorname|first\s+name|given\s+name|forename|prénom)\b|\bvor-',
                                re.IGNORECASE)
# "Name and surname" (a customer form) asks for the full name, like "Vor- und Nachname".
_FULL_NAME_WORDS = re.compile(r'\bname\s*(?:and|&|und|,|/|\+)\s*(?:surname|last\s+name|family\s+name|nachname|familienname)\b',
                              re.IGNORECASE)
_SALUTATION = SALUTATION


def name_part_issue(document_field, origin, candidates):
    """A first-name or last-name field takes exactly that part of a name.

    Contact grids often split a name ("Nachname* | Vorname*"). Knowledge stores
    the full name; a first or last name is offered only where it could be
    derived safely (see ``assistant_knowledge.name_part_candidates``). A full
    name in a part field, the wrong part, or a part in a full-name field waits
    for review.
    """
    label = document_field.label or ''
    last, first = bool(_LAST_NAME_WORDS.search(label)), bool(_FIRST_NAME_WORDS.search(label))
    # Exactly one part: "Vor- und Nachname" and "Name and surname" ask for the full name.
    if _FULL_NAME_WORDS.search(label):
        last = first = False
    asked = 'last' if last and not first else 'first' if first and not last else None
    for identifier in origin.knowledge_ids:
        candidate = candidates.get(identifier)
        if candidate is None:
            continue
        if candidate.name_part is not None:
            if candidate.name_part != asked:
                return 'name_part_mismatch'
            continue
        if asked is None:
            continue
        words = [word for word in candidate.value.split() if not _SALUTATION.match(word)]
        if len(words) > 1:
            return 'full_name_in_name_part_field'
    return None


def mixed_products_issue(origin, candidates):
    """One answer never combines values of different products (several-product runs)."""
    cited = list(origin.knowledge_ids) + [identifier for selection in origin.choice_selections
                                          for identifier in selection.knowledge_ids]
    products = {candidates[identifier].product_id for identifier in cited
                if identifier in candidates and candidates[identifier].product_id}
    return "answer_mixes_products" if len(products) > 1 else None


# A question that asks for a plant's Latin name. "Official name" or "Trade name" does not.
_BOTANICAL_WORDS = re.compile(
    r"botan\w*|latin\w*|latein\w*|scientific|wissenschaftlich\w*|species|spezies|genus|gattung|\binci\b",
    re.IGNORECASE)


def botanical_name_issue(document_field, origin, candidates):
    """The Latin botanical name answers only a question that asks for it.

    "Coffea arabica L." is not the official, legal or trade name of green coffee.
    """
    for identifier in origin.knowledge_ids:
        candidate = candidates.get(identifier)
        if candidate is not None and candidate.intent_id == "product.botanical_name":
            text = " ".join([document_field.label or "", *document_field.context_labels])
            if not _BOTANICAL_WORDS.search(text):
                return "botanical_name_for_other_name"
    return None


# Words that name each contact role of the employee directory (contact.<role>.*).
_ROLE_WORDS = {
    'management': r'manag\w*|director|geschäftsf\w*|ceo|owner|inhaber|leitung',
    'quality': r'quality|qualität\w*|\bqm\b|\bqa\b|qualite|qualité',
    'emergency': r'emergenc\w*|notfall\w*|24\s*h|out\s+of\s+hours|after\s+hours',
    'sales': r'sales|verkauf\w*|vertrieb\w*|commercial|angebot\w*',
    'purchasing': r'purchas\w*|einkauf\w*|procurement|buyer',
    'accounting': r'accounting|accounts|buchhaltung|finance|finanz\w*|invoic\w*|rechnung\w*',
    'warehouse': r'warehouse|lager\w*|logistic\w*|dispatch|lieferschein\w*',
    'manufacturing': r'production|produktion\w*|manufactur\w*|plant\s+manager|betriebsleit\w*',
    'order': r'order\w*|auftrag\w*|bestellung\w*',
    # Issuing invoices is its own responsibility on some forms ("Rechnungsstellung").
    'invoicing': r'rechnungsstellung|invoicing|billing|fakturier\w*',
}
# Responsibilities no directory role holds: a contact of another role is a guess.
_UNHELD_RESPONSIBILITY = re.compile(
    r'environment\w*|umwelt\w*|health\s*(?:&|and)\s*safety|arbeitssicherheit|occupational|haccp|'
    r'customs|zoll\w*|trade\s+compliance|sustainab\w*|nachhaltig\w*|food\s+defen[cs]e|security', re.IGNORECASE)


def contact_role_issue(document_field, origin, candidates):
    """A field that names a responsibility needs a contact who holds it.

    "Person responsible for Environmental Management" was filled with the
    management contact, and "HACCP manager" with the quality contact. A name,
    email or phone from contact.<role> fits only when the label names that role
    or no role at all; a responsibility no employee role holds stays for review.
    """
    label = document_field.label or ''
    named = {role for role, words in _ROLE_WORDS.items() if re.search(words, label, re.IGNORECASE)}
    for identifier in origin.knowledge_ids:
        candidate = candidates.get(identifier)
        parts = (candidate.intent_id if candidate is not None else '').split('.')
        if len(parts) < 3 or parts[0] != 'contact':
            continue
        if _UNHELD_RESPONSIBILITY.search(label):
            return 'contact_role_not_held'
        if named and parts[1] not in named:
            return 'contact_role_mismatch'
    return None


def alternative_activity_issue(document_field, origin, candidates):
    """Own-versus-external wording needs interpretation beyond a bare status."""
    words = normalized_words(document_field.label)
    if (re.search(r'\b(?:own|eigen\w*)\b', words)
            and re.search(r'\bextern\w*\b', words)
            and re.search(r'\b(?:or|oder)\b', words)
            and any(candidate is not None and candidate.response_type == 'boolean'
                    for candidate in (candidates.get(identifier) for identifier in origin.knowledge_ids))):
        return 'alternative_activity_needs_detail'
    return None


def literal_topic_issue(document_field, origin, candidates, company_context):
    """Flag a registered category difference without rejecting the answer.

    Unfamiliar wording remains the model's task. Only one unambiguous literal
    topic with a specific registered phrase/compound produces advice. Its category
    is not proof of a factual conflict: organic purchasing can also answer a
    raw-material question. Factual checks and final verification remain separate.
    """
    text = " " + normalized_words(document_field.label.split("?", 1)[0]) + " "
    observed, specific = set(), set()
    for identifier, topic in company_context.get("topic_vocabulary", {}).items():
        for alias in [topic["label"], *topic.get("aliases", ())]:
            words = normalized_words(alias)
            if words and " " + words + " " in text:
                observed.add(identifier)
                if len(words.split()) >= 2 or len(words) >= 12:
                    specific.add(identifier)
    if len(observed) != 1 or not observed <= specific:
        return None
    expected = next(iter(observed))
    selected = [candidates[identifier] for identifier in origin.knowledge_ids if identifier in candidates]
    if any(candidate.semantics is not None and candidate.semantics.topic != expected for candidate in selected):
        return "literal_topic_category_difference"
    return None


def customer_section_issue(origin, inventory, company_context, *, customer_target_ids=()):
    """An explicit native customer-review heading overrides a supplier guess.

    A location inside a part that the model's document map marked as completed
    by the customer is never written either (``customer_target_ids``).

    A table inherits only its immediately preceding nonempty block. Inside the
    table, explicit owner headings can change the owner again. Ordinary mentions
    of a customer, questions about customer approval and distant sections do not
    establish ownership.
    """
    if set(origin.target_ids) & set(customer_target_ids):
        return "customer_review_is_manual"
    if inventory is None:
        return None
    sources = {source.source_id: source for source in inventory.sources if not source.hidden}
    targets = {target.target_id: target for target in inventory.targets}
    indexes = [index for index, region in enumerate(inventory.regions)
               if set(origin.target_ids).intersection(region.target_ids)]
    if not indexes:
        return None
    names = [normalized_words(item["name"]) for item in company_context.get("reference_names", {}).get("customer", {}).values()]

    def owner(text):
        # "Buyer Standard Use Only: ☐ Approved ☐ Not Approved": only the text
        # before the first box can be a heading. With boxes, the text is otherwise a question.
        lead = re.split(r"[☐☒☑□]", text, maxsplit=1)[0]
        boxed = lead != text
        words = normalized_words(lead)
        if not words or len(words) > 300 or "?" in lead:
            return None
        if re.match(r"^(?:for supplier use only|supplier completion|(?:to be )?completed by (?:the )?supplier|"
                    r"(?:nur )?vom lieferanten auszufüllen)", words):
            return "supplier"
        if _customer_use_only(words, names):
            return "customer"          # "FOR BUYER INTERNAL USE ONLY", "For office use only"
        if boxed:
            return None
        if re.match(r"^(?:for (?:customer|client|buyer) use only|(?:to be )?completed by (?:the )?(?:customer|client|buyer)|"
                    r"for (?:the )?(?:customer|client|buyer)(?: s)? (?:review|approval)|"
                    r"(?:nur )?(?:vom|durch den) kunden auszufüllen|nur für (?:den )?interne[nr]? (?:gebrauch|verwendung))", words):
            return "customer"
        # "Laufzettel wird von <Kunde> Mitarbeitern bearbeitet": a short note that the
        # customer's own staff complete what follows. Never when it names the supplier.
        staff = re.search(r"\b(?:wird|werden) (?:von|vom) (?P<who>(?:\w+ ){0,5})mitarbeiter\w* "
                          r"(?:bearbeitet|ausgefüllt)\b", words)
        if staff and len(words.split()) <= 20 and not re.search(r"lieferant|supplier", staff.group("who")):
            return "customer"
        if re.match(r"^(?:(?:reviewed|checked|approved|verified) by|(?:geprüft|gepruft|freigegeben|genehmigt) durch)\b", words):
            if any(name and " " + name + " " in " " + words + " " for name in names):
                return "customer"
        return None

    def texts(index):
        return [sources[identifier].text for identifier in inventory.regions[index].source_ids
                if identifier in sources and sources[identifier].text.strip()
                and "cell_paragraph_index" not in dict(sources[identifier].coordinates)]

    index = min(indexes)
    first = targets[origin.target_ids[0]]
    position = dict(first.coordinates)
    table = position.get("table_index")
    if table is not None:
        start = next(number for number, region in enumerate(inventory.regions)
                     if any(dict(sources[identifier].coordinates).get("table_index") == table
                            for identifier in region.source_ids if identifier in sources))
        headings = [owner(text) for number in range(start, index + 1) for text in texts(number)]
        declared = [value for value in headings if value is not None]
        if declared:
            return "customer_review_is_manual" if declared[-1] == "customer" else None
        index = start - 1
    else:
        declared = [owner(text) for text in texts(index)]
        if "customer" in declared:
            return "customer_review_is_manual"
        index -= 1
    for number in range(index, -1, -1):
        visible = texts(number)
        if visible:
            return "customer_review_is_manual" if any(owner(text) == "customer" for text in visible) else None
    return None


def _customer_use_only(words, customer_names):
    """A short "... use only" heading reserved for the form's owner.

    The words before "use only" must say whose use it is: for, office, internal,
    official or standard, or a known customer name. "for supplier use only" is
    the supplier's and is checked before this.
    """
    match = re.match(r"^(?P<who>(?:\w+ ){0,5})use only\b", words)
    if match is None or re.search(r"\b(?:supplier|lieferant\w*)\b", match.group("who")):
        return False
    who = " " + match.group("who")
    return bool(re.search(r" (?:for|office|internal|official|standard) ", who)
                or any(name and " " + name + " " in who for name in customer_names))


def _contact_kinds(text):
    words = normalized_words(text)
    if re.search(r"\b(?:and|or|und|oder)\b|&", text, flags=re.IGNORECASE):
        return set()  # A compound label cannot identify one column's detail.
    patterns = {
        "email": r"\b(?:email|e mail)\b",
        "phone": r"\b(?:telephone|phone|telefon|tel)\b",
        "name": r"\bname\b",
        "position": r"\b(?:position|function|funktion|title)\b",
    }
    return {kind for kind, pattern in patterns.items() if re.search(pattern, words)}


def _contact_header_kind(source, inventory):
    location = dict(source.coordinates)
    if 'table_index' not in location and 'sheet_index' not in location:
        return None
    scope = 'table_index' if 'table_index' in location else 'sheet_index'
    headings = {kind for other in inventory.sources
                if not other.hidden and 'cell_paragraph_index' not in dict(other.coordinates)
                and dict(other.coordinates).get(scope) == location[scope]
                and dict(other.coordinates).get('row_index') == location.get('row_index')
                for kind in _contact_kinds(other.text)}
    observed = _contact_kinds(source.text)
    return next(iter(observed)) if len(headings) >= 2 and len(observed) == 1 else None


def native_contact_column(origin, inventory, *, answer_type):
    """Return an observed header/type only in a genuine contact-header row."""
    if inventory is None:
        return None, None
    for source in column_context(origin, inventory, answer_type=answer_type):
        kind = _contact_header_kind(source, inventory)
        if kind is not None:
            return source, kind
    return None, None


def _contact_citation_location_issue(origin, inventory):
    """A cited table-column heading cannot authorize another native area."""
    if inventory is None:
        return None
    cited = set(getattr(origin, 'question_source_ids', ()))
    positions = [dict(target.coordinates) for target in inventory.targets if target.target_id in origin.target_ids]
    for source in inventory.sources:
        if source.source_id not in cited or _contact_header_kind(source, inventory) is None:
            continue
        header = dict(source.coordinates)
        scope = 'table_index' if 'table_index' in header else 'sheet_index'
        # Column/type contradictions are checked against observed headers below.
        # This separate check only binds a cited grid to its own native area;
        # same-row label/answer pairs and merged headers remain legitimate.
        if any(position.get(scope) != header[scope] for position in positions):
            return 'native_column_citation_conflict'
    return None


# "Other (which one?)", "Andere, und zwar", "Sonstige (bitte angeben)": a free-text
# detail. A Yes/No value never answers it, even when the model reads it as a status.
# "Another quality standard", "other certifications", "weitere Zertifikate".
_OTHER_STANDARD = re.compile(
    r"\b(?:another|other|further|additional|andere[nrs]?|weitere[nrs]?|sonstige[nrs]?)\b"
    r"[^.?:]{0,40}?\b(?:standards?|certificat\w*|schemes?|zertifi\w*)",
    re.IGNORECASE)


def other_standard_issue(document_field, origin, candidates, inventory=None):
    """Two structural facts about "another standard"; the rest is the model's task.

    - A recognition such as GFSI is not a standard of its own (it recognises
      schemes like IFS and BRC).
    - A certificate the same table already lists in another row (for example
      "IFS Certification" above "Another Quality Standard") is not "another".
    """
    if not _OTHER_STANDARD.search(document_field.label):
        return None
    identifiers = [*origin.knowledge_ids,
                   *(identifier for selection in getattr(origin, "choice_selections", ())
                     for identifier in selection.knowledge_ids)]
    certificates = [candidates[identifier].certificate for identifier in identifiers
                    if identifier in candidates and candidates[identifier].certificate is not None]
    if any(certificate.kind == "recognition" for certificate in certificates):
        return "recognition_is_not_another_standard"
    listed = _other_rows_text(origin, inventory)
    for certificate in certificates:
        names = {certificate_alias_key(name) for name in (certificate.display_name, *certificate.aliases)}
        if any(_names_word(name, listed) for name in names):
            return "listed_standard_is_not_another"
    if _recognised_scheme_asked_elsewhere(document_field, origin, certificates, inventory):
        return "recognised_scheme_is_not_another"
    return None


_FOOD_SAFETY = re.compile(r"\b(?:food safety|lebensmittelsicherheit|sécurité des aliments|sécurité alimentaire|"
                          r"seguridad alimentaria|sicurezza alimentare)\b")


def food_safety_scheme_issue(document_field, origin, candidates):
    """A food-safety certification question needs a food-safety scheme.

    Customer form 2026-11-28: "another third party Food safety certification?" was
    answered Yes from Fair for Life. A scheme counts when a recognition in the
    catalogue lists it (GFSI: IFS, BRC, FSSC 22000) or is the recognition itself;
    any other certificate (organic, fair trade, religious, ...) stays manual.
    """
    if not _FOOD_SAFETY.search(normalized_words(document_field.label)):
        return None
    identifiers = [*origin.knowledge_ids,
                   *(identifier for selection in getattr(origin, "choice_selections", ())
                     for identifier in selection.knowledge_ids)]
    certificates = [candidates[identifier].certificate for identifier in identifiers
                    if identifier in candidates and candidates[identifier].certificate is not None]
    if any(certificate.kind == "certificate" and not certificate.recognised_by for certificate in certificates):
        return "not_a_food_safety_scheme"
    return None


def _names_word(name, text):
    return bool(name) and re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", text) is not None


def _recognised_scheme_asked_elsewhere(document_field, origin, certificates, inventory):
    """A GFSI scheme (IFS, BRC, ...) belongs to the document's own GFSI question.

    "Another third-party certification?" next to "Does the facility have GFSI
    certification?" asks for something beyond that GFSI scheme. A question that
    itself names the recognition ("another standard recognised by GFSI") is
    exempt: there a recognised scheme is exactly what is asked.
    """
    if inventory is None:
        return False
    own = set(getattr(origin, "question_source_ids", ()))
    question = certificate_alias_key(document_field.label)
    elsewhere = certificate_alias_key(" ".join(source.text for source in inventory.sources
                                               if source.source_id not in own and not source.hidden))
    for certificate in certificates:
        for names in certificate.recognised_by.values():
            keys = {certificate_alias_key(name) for name in names}
            if (not any(_names_word(key, question) for key in keys)
                    and any(_names_word(key, elsewhere) for key in keys)):
                return True
    return False


def _other_rows_text(origin, inventory):
    """Normalized text of the other rows of the table holding this answer."""
    if inventory is None:
        return ""
    targets = {target.target_id: target for target in inventory.targets}
    positions = [dict(targets[identifier].coordinates) for identifier in origin.target_ids if identifier in targets]
    tables = {position.get("table_index") for position in positions}
    rows = {position.get("row_index") for position in positions}
    if len(tables) != 1 or None in tables:
        return ""
    table = tables.pop()
    texts = [source.text for source in inventory.sources
             if dict(source.coordinates).get("table_index") == table
             and dict(source.coordinates).get("row_index") not in rows and source.parent_id != "body"]
    return certificate_alias_key(" ".join(texts))


_OTHER_DETAIL = re.compile(
    r"^(?:\d+\s+)*(?:other|others|andere|anderes|sonstige|sonstiges|altro|autre)\b.*"
    r"\b(?:which|specify|und zwar|welche\w*|bitte angeben|please name|specificare|preciser)\b")


# The contact detail a fact holds, read from the last part of its meaning ID
# ("contact.sales.name", "person.function", "contact.emergency.role").
_FACT_DETAIL = {"name": "name", "phone": "phone", "mobile": "phone", "email": "email",
                "function": "position", "role": "position", "position": "position"}
# A line asking for a place AND a date ("Ort, Datum", "Place, date", "Lieu et date").
_PLACE_AND_DATE = re.compile(r"\b(?:ort|place|lieu|luogo|lugar|miejsce)\b.*\b(?:datum|date|data|fecha)\b"
                             r"|\b(?:datum|date|data|fecha)\b.*\b(?:ort|place|lieu|luogo|lugar|miejsce)\b")


# A label asking for a code, number, type or category, and not for a name
# ("Supplier Code", "Choose the type of products"): a name never answers it.
_CODE_OR_TYPE = re.compile(r"\b(?:code|codes|number|numbers|nummer|numéro|numero|id|type|types|"
                           r"typ|art|category|categories|kategorie|catégorie)\b")
_NAME_WORDS = re.compile(r"\b(?:name|names|nom|bezeichnung|designation|désignation|firma|company|unternehmen|"
                         r"person|contact|kontakt|ansprechpartner\w*|signatory|responsible)\b")
_NAME_DETAILS = {"name", "legal_name", "trade_name", "display_name"}


def name_for_code_issue(document_field, origin, candidates):
    """Customer forms 2026-11-28: a legal or product name written where a code or type was asked."""
    label = normalized_words(document_field.label)
    if not _CODE_OR_TYPE.search(label) or _NAME_WORDS.search(label):
        return None
    selected = [candidates[identifier] for identifier in origin.knowledge_ids if identifier in candidates]
    if selected and all(candidate.intent_id.rsplit(".", 1)[-1] in _NAME_DETAILS for candidate in selected):
        return "requested_code_or_type_but_name"
    return None


# A meaning may state what it does NOT answer: "It is one detail, not a description
# of the whole metal detection procedure" (docs/KNOWLEDGE_BASE.md).
_EXCLUDED_WHOLE = re.compile(r"\bnot (?:a|the) (?:description of (?:the|a) )?whole ([^.;]+)", re.IGNORECASE)


def excluded_whole_issue(document_field, origin, company_context):
    """Refuse a fact whose own meaning excludes the whole thing the question asks about.

    Customer form 2026-11-28: the reject-mechanism detail answered "brief description
    of the procedure implemented for metal detection" against its stated meaning.
    """
    label_words = set(normalized_words(document_field.label).split())
    meanings = {answer["id"]: (answer.get("meaning") or {}).get("description") or ""
                for answer in company_context.get("eligible_answers", ())}
    for identifier in origin.knowledge_ids:
        excluded = _EXCLUDED_WHOLE.search(meanings.get(identifier, ""))
        words = {word for word in normalized_words(excluded.group(1)).split() if len(word) > 3} if excluded else set()
        if words and words <= label_words:
            return "meaning_excludes_whole_request"
    return None


# A label naming a postcode and a city over two cells of its row ("PLZ, Ort / Zip
# Code, City"): the part named first belongs in the first cell (customer form 2026-11-28).
_POSTCODE_WORD = re.compile(r"\b(?:plz|postleitzahl|zip|postcode|postal code|code postal|cap|kod pocztowy)\b")
_CITY_WORD = re.compile(r"\b(?:ort|city|town|ville|stadt|località|citta|miasto|ciudad)\b")
_ADDRESS_PART = {"postal_code": "postcode", "city": "city"}


def label_part_order_issue(document_field, origin, candidates, inventory):
    """The postcode or city fact must sit in the cell matching its place in the label."""
    label = normalized_words(document_field.label)
    postcode, city = _POSTCODE_WORD.search(label), _CITY_WORD.search(label)
    if inventory is None or not postcode or not city or len(origin.target_ids) != 1:
        return None
    selected = [candidates[identifier] for identifier in origin.knowledge_ids if identifier in candidates]
    parts = {_ADDRESS_PART.get(candidate.intent_id.rsplit(".", 1)[-1]) for candidate in selected}
    if len(parts) != 1 or None in parts:
        return None
    order = ["postcode", "city"] if postcode.start() < city.start() else ["city", "postcode"]
    position = dict(next(target.coordinates for target in inventory.targets
                         if target.target_id == origin.target_ids[0]))
    row_keys = ("table_index", "row_index") if "table_index" in position else ("sheet_index", "row_index")
    column_key = "cell_index" if "table_index" in position else "column_index"
    columns = sorted({dict(target.coordinates)[column_key] for target in inventory.targets
                      if target.kind == NativeTargetKind.BLANK_TEXT
                      and all(dict(target.coordinates).get(key) == position.get(key) for key in row_keys)})
    if len(columns) != 2 or position.get(column_key) not in columns:
        return None      # one cell holds both parts, or the row has other answer cells too
    if parts.pop() != order[columns.index(position[column_key])]:
        return "label_part_order_conflict"
    return None


def contact_detail_issue(origin, candidates):
    """A name, position, phone or e-mail request needs facts of that same detail.

    Customer form 2026-11-28: "Job Title" was answered with the sales contact's name
    fact. The detail is read from the fact's meaning ID, never from the value.
    """
    request = getattr(origin, "request", None)
    if request is None or request.kind not in {"name", "position", "phone", "email"}:
        return None
    selected = [candidates[identifier] for identifier in origin.knowledge_ids if identifier in candidates]
    details = {_FACT_DETAIL.get(candidate.intent_id.rsplit(".", 1)[-1]) for candidate in selected}
    # Only when no selected fact holds the asked detail: "Name & position" may combine both.
    if selected and None not in details and request.kind not in details:
        return "requested_detail_kind_conflict"
    return None


def place_and_date_issue(document_field, origin, candidates):
    """A "place, date" line answered without any date is incomplete, so it stays blank."""
    if not _PLACE_AND_DATE.search(normalized_words(document_field.label)):
        return None
    selected = [candidates[identifier] for identifier in origin.knowledge_ids if identifier in candidates]
    if selected and not any(candidate.response_type == "date" for candidate in selected):
        return "place_and_date_requires_both"
    return None


def answer_value_issue(document_field, origin, candidates, inventory=None):
    """Reject explicit value-kind contradictions; never select another answer.

    Unfamiliar wording remains the model's task. These checks apply only when
    the requested kind is explicit, including an observed native column label.
    They neither select facts by aliases nor infer missing company facts.
    """
    if document_field.options:
        return None
    reason = (contact_detail_issue(origin, candidates) or place_and_date_issue(document_field, origin, candidates)
              or name_for_code_issue(document_field, origin, candidates)
              or label_part_order_issue(document_field, origin, candidates, inventory))
    if reason:
        return reason
    if _OTHER_DETAIL.search(normalized_words(document_field.label)) and any(
            candidates[identifier].response_type == "boolean"
            or normalized_words(candidates[identifier].value) in {"yes", "no", "ja", "nein"}
            for identifier in origin.knowledge_ids if identifier in candidates):
        return "requested_detail_but_boolean_fact"
    if document_field.text_span is not None:
        # A shared paragraph can label several different inline blanks. Its
        # full label does not establish the kind of each individual answer.
        if inventory is None:
            return None
        sources = {target.source_id for target in inventory.targets if target.target_id in origin.target_ids}
        spans = {target.text_span for target in inventory.targets if target.source_id in sources
                 and target.kind in {NativeTargetKind.TEXT_PLACEHOLDER, NativeTargetKind.LABEL_END}}
        if len(spans) > 1:
            return None
    selected = [candidates[identifier] for identifier in origin.knowledge_ids if identifier in candidates]
    interpretation = getattr(origin, "request", None)
    if normalized_words(document_field.label) in {
            "website", "web site", "company website", "web address", "website address",
            "url", "homepage", "webseite", "webadresse", "internetadresse"}:
        for candidate in selected:
            value = candidate.value.strip()
            try:
                url = urlsplit(value if '://' in value else 'https://' + value)
                valid = (url.scheme in {'http', 'https'} and url.hostname and '.' in url.hostname
                         and not url.username and not any(character.isspace() for character in value)
                         and re.fullmatch(r'[\w.-]+', url.hostname))
            except ValueError:
                valid = False
            if not valid:
                return 'requested_website_but_other_value'
    requested = interpretation.kind if interpretation and interpretation.kind != "other" else requested_answer_kind(document_field)
    if requested and requested != "status" and any(
            candidate.response_type == "boolean" or normalized_words(candidate.value) in {"yes", "no", "ja", "nein"}
            for candidate in selected):
        return "requested_detail_but_boolean_fact"

    kinds = _contact_kinds(document_field.label)
    literal_kind = {"name": "name", "position": "position", "function": "position",
                    "funktion": "position", "title": "position", "date": "date", "datum": "date"}.get(
                        normalized_words(document_field.label))
    if (literal_kind and interpretation and interpretation.kind in {"name", "position", "date", "phone", "email"}
            and interpretation.kind != literal_kind):
        return "requested_detail_kind_conflict"
    # A model's mistaken interpretation cannot turn an explicit completion
    # detail into a Yes/No slot. This rejects a type contradiction; it never
    # chooses an answer or names a person.
    label_words = normalized_words(document_field.label)
    explicit_detail = (bool(kinds) and requested_answer_kind(document_field) != "status"
                       or label_words in {"date", "datum"})
    if explicit_detail and any(candidate.response_type == "boolean" for candidate in selected):
        return "requested_detail_but_boolean_fact"
    _, native_kind = native_contact_column(origin, inventory, answer_type=document_field.answer_type)
    # A Yes/No never fills a Name/Position/Phone/E-mail column (customer form 2026-11-28:
    # the contact row "Manufacturing" was read as "Do you manufacture?" and got "Yes").
    if native_kind in {"name", "position", "phone", "email"} and any(
            candidate.response_type == "boolean" for candidate in selected):
        return "requested_detail_but_boolean_fact"
    cited_kind = next(iter(kinds)) if len(kinds) == 1 else None
    observed_kind = native_kind or cited_kind
    interpreted_kind = interpretation.kind if interpretation and interpretation.kind in {"name", "position", "phone", "email", "date"} else None
    if observed_kind in {"phone", "email", "name", "position"} and interpreted_kind and observed_kind != interpreted_kind:
        return "requested_detail_kind_conflict"
    if native_kind and (len(kinds) > 1 or cited_kind and native_kind != cited_kind):
        # The model cited the row label or the whole header row instead of this
        # cell's own column header. Since v0.9.9 that is accepted only when the
        # model's declared answer kind equals the observed column type (phone
        # answer in a Phone column). Otherwise the field stays for review.
        # Value-format, meaning and other-table checks still apply.
        if interpreted_kind != native_kind:
            return 'native_column_citation_conflict'
    citation_issue = _contact_citation_location_issue(origin, inventory)
    if citation_issue:
        return citation_issue
    kind = observed_kind if observed_kind in {"phone", "email"} else interpreted_kind
    if kind == "email" and any("@" not in candidate.value for candidate in selected):
        return "requested_email_but_other_value"
    if kind == "phone" and any(not re.fullmatch(r"[+\d()\s./-]+(?:\s*(?:ext\.?|x)\s*\d+)?", candidate.value,
                                               flags=re.IGNORECASE)
                              or not any(character.isdigit() for character in candidate.value) for candidate in selected):
        return "requested_phone_but_other_value"
    return None
