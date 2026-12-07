"""Reject explicit native responsibility/scope contradictions without matching.

These checks use observed table geometry and registered contact question aliases.
They do not choose a replacement fact or require known wording for every question.
"""

import re

from questionnaire.semantics import normalized_words
from models.interpretation import NativeTargetKind


_AFTER_HOURS = re.compile(r"\b(?:outside (?:normal )?office hours|out of (?:office )?hours|after hours|24 7|"
                          r"24 (?:hour|hours|h|stunden)|ausserhalb (?:der )?(?:büro|geschäfts|arbeits)zeiten)\b")
_BACKUP_CONTACT = re.compile(r"\b(?:second|secondary|backup|alternate|zweite[rns]?|ersatz)\b")
_CONTACT_LABEL = re.compile(r"\b(?:contact|ansprechpartner|kontaktperson)\b")


def _table_contact_context(origin, inventory):
    """Read the nearest table heading and preceding contact labels, not groups."""
    sources = {source.source_id: source for source in inventory.sources if not source.hidden}
    target = next((target for target in inventory.targets if target.target_id in origin.target_ids), None)
    position = dict(target.coordinates) if target is not None else {}
    table = position.get("table_index")
    if table is None:
        return "", ""
    if "cell_paragraph_index" in position:
        preceding = [source for source in sources.values()
            if all(dict(source.coordinates).get(key) == position[key]
                   for key in ("table_index", "row_index", "cell_index"))
            and source.text_span is None
            and dict(source.coordinates).get("cell_paragraph_index", float("inf")) < position["cell_paragraph_index"]
            and source.text.strip()]
        contact_label = ""
        for source in sorted(preceding, key=lambda source: dict(source.coordinates)["cell_paragraph_index"], reverse=True):
            words = normalized_words(source.text)
            if _AFTER_HOURS.search(words):
                return source.text, contact_label
            if _CONTACT_LABEL.search(words):
                contact_label = contact_label or source.text
            elif not _contact_detail(source.text):
                break  # Another question/heading ends the local contact block.
    rows = [source for source in sources.values()
            if dict(source.coordinates).get("table_index") == table
            and "cell_paragraph_index" not in dict(source.coordinates)
            and dict(source.coordinates)["row_index"] <= position["row_index"] and source.text.strip()]
    headings = [source.text for source in rows if source.column_span > 1
                and dict(source.coordinates)["cell_index"] == 0 and len(source.text) <= 300
                and "?" not in source.text]
    if not headings:
        start = next(index for index, region in enumerate(inventory.regions)
                     if any(identifier in sources and dict(sources[identifier].coordinates).get("table_index") == table
                            for identifier in region.source_ids))
        for region in reversed(inventory.regions[:start]):
            visible = [sources[identifier] for identifier in region.source_ids
                       if identifier in sources and sources[identifier].text.strip()]
            if visible:
                # Only the immediately preceding nonempty body paragraph can
                # head this table; another table ends inherited context.
                if all("table_index" not in dict(source.coordinates) for source in visible):
                    headings = [" ".join(source.text for source in visible)]
                break
    labels = [source for source in rows
              if dict(source.coordinates)["cell_index"] < position["cell_index"]
              and _CONTACT_LABEL.search(normalized_words(source.text))]
    label = max(labels, key=lambda source: (dict(source.coordinates)["row_index"],
                dict(source.coordinates)["cell_index"])).text if labels else ""
    return headings[-1] if headings else "", label


def native_after_hours_role(origin, inventory):
    """Expose the same explicit responsibility constraint used by validation."""
    if inventory is None:
        return None
    sources = {source.source_id: source for source in inventory.sources}
    question = " ".join(sources[identifier].text for identifier in origin.question_source_ids if identifier in sources)
    heading, contact_label = _table_contact_context(origin, inventory)
    if not _AFTER_HOURS.search(normalized_words(question + " " + heading)):
        return None
    role = "emergency.after_hours"
    if _BACKUP_CONTACT.search(normalized_words(contact_label + " " + question)):
        role += ".secondary"
    return role


def _after_hours_contact_issue(origin, candidates, company_context, inventory):
    if not origin.knowledge_ids:
        return None
    role = native_after_hours_role(origin, inventory)
    if role is None:
        return None
    sources = {source.source_id: source for source in inventory.sources}
    question = " ".join(sources[identifier].text for identifier in origin.question_source_ids if identifier in sources)
    contacts = company_context.get("current_contacts", {})
    # Every current holder of the 24-hour responsibility: "emergency.after_hours", "emergency.after_hours#2" ...
    holders = {key: contact for key, contact in contacts.items() if key.split("#")[0] == role}
    if not holders and role.endswith(".secondary"):
        # "Second contact person" in a 24-hour grid: without a backup responsibility, the 24-hour
        # responsibility's further holders fill it ("emergency.after_hours#2"), never its first one.
        primary = role.removesuffix(".secondary")
        holders = {key: contact for key, contact in contacts.items() if key.startswith(primary + "#")}
    if not holders:
        return "requested_contact_role_unavailable"
    request = getattr(origin, "request", None)
    detail = _contact_detail(question) or (request.kind if request else None)
    detail = "function" if detail == "position" else detail
    selected = [set(candidates[identifier].component_fact_ids or [candidates[identifier].fact_id])
                for identifier in origin.knowledge_ids if identifier in candidates]
    # The model may name another responsibility (a customer form, 2026: "emergency" in a 24-hour grid) as long
    # as the answer is a 24-hour holder's own detail; the facts decide, not the role name.
    named_detail = detail in {"name", "email", "phone", "function"}
    has_detail = False
    for contact in holders.values():
        details = contact["detail_fact_ids"]
        key = "role" if detail == "function" and "function" not in details else detail
        if named_detail and key not in details:
            continue
        has_detail = True
        expected = {details[key]} if key in details else set(details.values())
        if all(facts <= expected for facts in selected):
            return None
    if named_detail and not has_detail:
        return "requested_contact_detail_unavailable"
    # An employee is one person (2026-11-29): a name from their emergency entry is still the
    # same 24-hour holder's name. Fact IDs say whose they are ("person.<person_id>....").
    people = {contact.get("person_id") for contact in holders.values()} - {None}
    if people and selected and all(_same_person_detail(candidates[identifier], people, detail)
                                   for identifier in origin.knowledge_ids if identifier in candidates):
        return None
    return "native_contact_responsibility_answer_conflict"


def _same_person_detail(candidate, people: set[str], detail: str | None) -> bool:
    """The answer is one of these people's own details, of the asked kind (name, phone, ...)."""
    facts = candidate.component_fact_ids or [candidate.fact_id]
    kind = {"role": "function", "position": "function"}.get(candidate.intent_id.rsplit(".", 1)[-1],
                                                            candidate.intent_id.rsplit(".", 1)[-1])
    return (all(any(fact.startswith(f"person.{person}.") for person in people) for fact in facts)
            and (detail is None or kind == detail))


def _label_rows(origin, inventory):
    """Return the label and preceding aligned rows in this table/sheet only."""
    if inventory is None or len(origin.question_source_ids) != 1 or len(origin.target_ids) != 1:
        return None, None, ()
    label = next((source for source in inventory.sources if source.source_id == origin.question_source_ids[0]), None)
    target = next((item for item in inventory.targets if item.target_id == origin.target_ids[0]), None)
    if label is None or target is None or target.kind != NativeTargetKind.BLANK_TEXT:
        return None, None, ()
    position, destination = dict(label.coordinates), dict(target.coordinates)
    scope = "table_index" if "table_index" in position else "sheet_index"
    column = "cell_index" if scope == "table_index" else "column_index"
    if (scope not in position or "cell_paragraph_index" in position or "cell_paragraph_index" in destination
            or position.get(scope) != destination.get(scope) or position.get("row_index") != destination.get("row_index")
            or position[column] >= destination[column]):
        return None, None, ()
    rows = {}
    for source in inventory.sources:
        location = dict(source.coordinates)
        if (source.hidden or source.has_formula or not source.text.strip() or "cell_paragraph_index" in location
                or location.get(scope) != position[scope] or location["row_index"] >= position["row_index"]):
            continue
        if location[column] <= position[column] < location[column] + source.column_span:
            rows.setdefault(location["row_index"], []).append(source)
    previous = []
    for _, items in sorted(rows.items(), reverse=True):
        if len(items) != 1:
            break  # An ambiguous row also ends any inherited context.
        previous.append(items[0])
    return label, target, tuple(previous)


def _contact_detail(text):
    words = normalized_words(text).split()
    vocabulary = {
        "email": {"email", "e", "mail"},
        "phone": {"phone", "telephone", "tel", "number", "telefon", "telefonnummer"},
        "name": {"name", "surname", "first", "last", "vorname", "nachname"},
        "position": {"position", "function", "title", "funktion"},
    }
    return next((kind for kind, aliases in vocabulary.items()
                 if words and set(words) <= aliases and set(words) - {"number", "first", "last", "e"}), None)


def native_contact_issue(origin, candidates, company_context, inventory):
    """Generic Phone/Email rows inherit an unambiguous registered contact label.

    A different question or merged section ends the block. Equal names/values
    cannot establish a responsibility, and adjacent contact columns are untouched.
    """
    issue = _after_hours_contact_issue(origin, candidates, company_context, inventory)
    if issue:
        return issue
    label, _, previous = _label_rows(origin, inventory)
    detail = _contact_detail(label.text) if label is not None else None
    if detail is None or not origin.knowledge_ids:
        return None
    aliases = {}
    contacts = company_context.get("current_contacts", {})
    for role, contact in contacts.items():
        name_id = contact["detail_fact_ids"].get("name")
        for identifier in contact["answer_ids"]:
            candidate = candidates.get(identifier)
            if candidate is None or set(candidate.component_fact_ids or [candidate.fact_id]) != {name_id}:
                continue
            for questions in candidate.questions.values():
                for question in questions:
                    aliases.setdefault(normalized_words(question), set()).add(role)
    row = dict(label.coordinates)["row_index"]
    for source in previous:
        if source.column_span != label.column_span or dict(source.coordinates)["row_index"] != row - 1:
            return None
        row -= 1
        if _contact_detail(source.text):
            continue
        roles = aliases.get(normalized_words(source.text), ())
        if len(roles) != 1:
            return None
        facts = contacts[next(iter(roles))]["detail_fact_ids"]
        expected = facts.get(detail) if detail != "position" else facts.get("function", facts.get("role"))
        if expected is None:
            return "requested_contact_detail_unavailable"
        if any(not set(candidates[identifier].component_fact_ids or [candidates[identifier].fact_id]) <= {expected}
               for identifier in origin.knowledge_ids if identifier in candidates):
            return "native_contact_responsibility_answer_conflict"
        return None
    return None


def indistinguishable_choice_fields(fields, origins, inventory=None):
    """Repeated binary groups need different observed question/context citations.

    The model still chooses every group. This check never pairs controls or
    infers a subquestion from paragraph ordinals; ambiguous fields remain manual.
    """
    if inventory is None:
        return set()
    target_sources = {target.target_id: target.source_id for target in inventory.targets}
    groups = {}
    for field, origin in zip(fields, origins, strict=True):
        if {option.label for option in field.options} in ({"Yes", "No"}, {"Yes", "No", "N/A"}):
            key = frozenset(origin.question_source_ids + origin.context_source_ids)
            containers = frozenset(target_sources[identifier] for identifier in origin.target_ids)
            groups.setdefault(key, []).append((field.field_index, containers))
    # Multiple inline questions may share their only available paragraph S ID.
    # Require distinct citations only for groups in different text containers.
    return {index for group in groups.values() if len({containers for _, containers in group}) > 1
            for index, _ in group}


_INTERVAL = re.compile(r"\b(?:annual(?:ly)?|yearly|monthly|weekly|daily|once a year|every \d+|"
                       r"(?:jährlich|monatlich|wöchentlich|täglich)(?:e[nmrs]?)?)\b")
_REGULAR = re.compile(r"\b(?:regular(?:ly)?|periodic(?:ally)?|regelmäßig|regelmässig)\b")


def frequency_claim_issue(document_field, origin, candidates, company_context):
    """An explicitly unspecified regularity status cannot prove an interval."""
    if not _INTERVAL.search(normalized_words(document_field.label)):
        return None
    answers = {answer["id"]: answer for answer in company_context.get("eligible_answers", ())}
    facts = company_context.get("fact_context", {})
    for identifier in origin.knowledge_ids:
        candidate = candidates.get(identifier)
        if candidate is None or candidate.response_type != "boolean":
            continue
        claim = " ".join([candidate.label, answers.get(identifier, {}).get("meaning", {}).get("description", ""),
            *(facts.get(fact, {}).get("notes", "") or "" for fact in candidate.component_fact_ids or [candidate.fact_id])])
        if _REGULAR.search(normalized_words(claim)) and not _INTERVAL.search(normalized_words(claim)):
            return "regularity_does_not_establish_frequency"
    return None


def inspection_claim_issue(document_field, origin, candidates, company_context):
    """Available specifications do not prove performed inspections/analysis."""
    words = normalized_words(document_field.label.split('?', 1)[0])
    performs_checks = re.search(r"\b(?:perform|carry out|conduct|durchführen)(?: \w+){0,3} "
        r"(?:quality controls?|quality checks?|inspections?|tests?|testing|analys[ei]s|analysen|qualitätskontrollen|prüfungen)\b",
        words)
    analyses_material = re.search(r"\b(?:analyse|analyze|analysieren|prüfen) "
        r"(?:(?:each|every|all|jeden?|alle) )?(?:batches|batch|raw materials?|products?|chargen?|rohstoffe?)\b", words)
    material_is_tested = re.search(r"\b(?:batches|batch|raw materials?|products?|chargen?|rohstoffe?)"
        r"(?: \w+){0,4} (?:analysed|analyzed|tested|inspected|analysiert|geprüft)\b", words)
    if not (performs_checks or analyses_material or material_is_tested):
        return None
    facts = company_context.get("fact_context", {})
    if any(facts.get(fact, {}).get("predicate", "").endswith(".specifications_available")
           for identifier in origin.knowledge_ids if (candidate := candidates.get(identifier)) is not None
           for fact in candidate.component_fact_ids or [candidate.fact_id]):
        return "specifications_do_not_establish_inspections"
    return None


_GLOBAL_SCOPE = re.compile(r"\b(?:worldwide|globally|company wide|group wide|all (?:sites|locations|facilities)|"
                           r"weltweit|unternehmensweit|konzernweit|allen standorten)\b")
_SITE_SCOPE = re.compile(r"\b(?:site|facility|factory|plant|standort|betriebsstätte|werk)\b")


def delivery_scope_issue(document_field, origin, candidates, company_context):
    """A general portfolio does not establish actual ordered/delivered goods."""
    question = normalized_words(document_field.label)
    goods = r'(?:products|goods|items|(?:raw )?materials)'
    transaction = r'(?:delivered|supplied|ordered|contracted)'
    delivered = re.search(
        rf'\b(?:{transaction} {goods}|{goods} {transaction}|'
        r'(?:gelieferte|bestellte|vertraglich vereinbarte) (?:produkte|waren|rohstoffe))\b', question)
    site_products = _SITE_SCOPE.search(question) and re.search(r'\b(?:products?|produkte)\b', question)
    if not delivered and not site_products:
        return None
    facts = company_context.get('fact_context', {})
    for identifier in origin.knowledge_ids:
        candidate = candidates.get(identifier)
        if candidate is not None:
            predicates = {facts.get(fact, {}).get('predicate')
                          for fact in candidate.component_fact_ids or [candidate.fact_id]}
            if delivered and 'organization.product_portfolio' in predicates:
                return 'portfolio_does_not_establish_delivered_products'
            if site_products and predicates & {'organization.product_portfolio', 'organization.description'}:
                return 'company_overview_does_not_establish_site_products'
    return None


def native_quantity_scope_issue(document_field, origin, candidates, inventory):
    """An explicitly worldwide quantity cannot establish a site's quantity."""
    question = normalized_words(document_field.label)
    if _GLOBAL_SCOPE.search(question):
        return None
    site_question = bool(_SITE_SCOPE.search(question))
    label, target, previous = _label_rows(origin, inventory)
    if not site_question and label is not None:
        column = "cell_index" if "table_index" in dict(label.coordinates) else "column_index"
        for source in previous:
            position = dict(source.coordinates)
            # Only a heading spanning both the question and response columns
            # supplies section scope; an earlier ordinary question cannot.
            if position[column] + source.column_span > dict(target.coordinates)[column]:
                site_question = len(source.text) <= 150 and "?" not in source.text and bool(
                    _SITE_SCOPE.search(normalized_words(source.text)))
                break
    if site_question and any(candidate.response_type in {"number", "quantity"}
                             and _GLOBAL_SCOPE.search(normalized_words(candidate.value))
                             for identifier in origin.knowledge_ids if (candidate := candidates.get(identifier))):
        return "global_quantity_does_not_establish_site_quantity"
    return None


def scattered_contact_details(placed, candidates, company_context, inventory) -> set[int]:
    """Fields whose contact detail sits apart from the other details of the same contact.

    One contact's details belong together: in a row (Position | Name | Phone |
    Email) or in a column (Name, Phone, Email under each other). When a table
    holds a contact's details side by side in one row, a further detail of that
    contact in another row and in a column without its other details is a
    misplaced answer (live check 2026-11-29: the emergency contact's email one
    row below his name and phone). It stays for review. Python never moves it.

    A contact is one responsibility (emergency, purchasing, ...), not a person:
    one person may fill a Purchasing row and an Accounting row of the same table.
    ``placed`` lists (field_index, target_ids, knowledge_id) of accepted answers.
    """
    if inventory is None:
        return set()
    owners = {}      # answer ID -> (responsibility, detail)
    for role, contact in company_context.get("current_contacts", {}).items():
        details = {fact_id: detail for detail, fact_id in contact["detail_fact_ids"].items()}
        for answer_id in contact["answer_ids"]:
            candidate = candidates.get(answer_id)
            used = {details.get(fact_id) for fact_id in (candidate.component_fact_ids or [candidate.fact_id])} if candidate else set()
            if len(used) == 1 and None not in used:
                owners[answer_id] = (role, used.pop())
    positions = {target.target_id: dict(target.coordinates) for target in inventory.targets}
    groups: dict[tuple, list[tuple[int, int, int, str]]] = {}
    for index, target_ids, knowledge_id in placed:
        if knowledge_id not in owners or not target_ids or target_ids[0] not in positions:
            continue
        contact, detail = owners[knowledge_id]
        position = positions[target_ids[0]]
        area = ("table", position["table_index"]) if "table_index" in position else ("sheet", position.get("sheet_index"))
        column = position.get("cell_index", position.get("column_index"))
        if area[1] is None or column is None or "row_index" not in position:
            continue
        groups.setdefault((area, contact), []).append((index, position["row_index"], column, detail))
    scattered = set()
    for entries in groups.values():
        rows: dict[int, set[str]] = {}
        for _, row, _, detail in entries:
            rows.setdefault(row, set()).add(detail)
        if not any(len(details) >= 2 for details in rows.values()):
            continue          # no row holds this person side by side: a column layout or a single answer
        for index, row, column, detail in entries:
            alone_in_row = rows[row] == {detail} and sum(entry[1] == row for entry in entries) == 1
            column_has_others = any(entry[2] == column and entry[3] != detail for entry in entries)
            if alone_in_row and not column_has_others:
                scattered.add(index)
    return scattered
