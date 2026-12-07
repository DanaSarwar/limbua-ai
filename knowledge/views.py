"""Human-facing, read-only groupings over an already redacted knowledge snapshot.

The groups are navigation, not new answer records or an identity migration.
Every fact belongs to exactly one main category and one displayed entry.
"""

from collections import defaultdict
from hashlib import sha256
import json
import re
import unicodedata


# Categories follow the sections stored on each topic (knowledge contract 1.6.0),
# plus employees and the facts whose topics fall into more than one section.
CATEGORIES = ('company', 'employees', 'certificates', 'quality', 'hygiene', 'allergens',
              'product', 'operations', 'responsibility', 'unclassified')


def display_person_name(value: str) -> str:
    """Remove salutations for display only, without changing the stored answer."""
    return re.sub(r'^(?:(?:mr|mrs|ms|miss|herr|frau|dr)\.?\s+)+', '',
                  unicodedata.normalize('NFKC', value).strip(), flags=re.I)


def contact_value_key(attribute: str, value: str) -> str:
    if attribute == 'phone':
        # An explicit optional trunk prefix is a formatting convention after
        # an international code. Keep ordinary zeroes in the actual number.
        value = re.sub(r'^((?:\+|00)\s*\d{1,3})[\s.-]*\(0\)', r'\1', value.strip())
        digits = re.sub(r'\D', '', value)
        return digits.removeprefix('00')
    if attribute == 'name':
        return ' '.join(display_person_name(value).casefold().split())
    return value.strip().casefold()


def build_knowledge_views(records: dict[str, dict]) -> dict:
    """Use sanitized records only, so derived titles cannot bypass redaction."""
    facts = {key: record for key, record in records.items() if record['kind'] == 'facts'}
    entries: list[dict] = []
    owners: dict[str, str] = {}

    def add(category, identity, title, fact_keys, *, kind='entry', assignments=None,
            topic=None, catalog_keys=None, reason=None):
        key = f"views.{category}.{sha256(identity.encode()).hexdigest()[:20]}"
        keys = sorted(set(fact_keys))
        entry = {
            'key': key, 'kind': kind, 'id': key.removeprefix('views.'),
            'title': title, 'subtitle': '', 'values': None, 'source_url': None,
            'section': category, 'fact_keys': keys,
            'topics': sorted({topic for fact in keys for topic in facts[fact]['topics']}),
            'flags': sorted({flag for fact in keys for flag in facts[fact]['flags'] if flag != 'approved'}),
            'related': {'facts': keys, 'catalog': catalog_keys or []},
            'raw': {'assignments': assignments or [], 'topic': topic, 'reason': reason},
        }
        entries.append(entry)
        for fact in keys:
            if fact in owners:
                raise ValueError('A knowledge view attempted to count a fact twice.')
            owners[fact] = key

    def attribute(fact_key):
        return facts[fact_key]['raw']['predicate'].rsplit('.', 1)[-1]

    def values(keys, field):
        return [facts[key]['values']['en'] for key in keys
                if attribute(key) == field and facts[key]['values'] is not None]

    # Keep role, scope and evidence boundaries inside each displayed employee.
    assignments = []
    directory_enabled = any(record['kind'] == 'employee_assignments' for record in records.values())
    assigned_facts = set()
    for record in records.values():
        if record['kind'] != 'employee_assignments':
            continue
        raw = record['raw']
        person_key = f"people.{raw['person_id']}"
        assigned_facts.update(record['related']['facts'])
        assignments.append({
            'key': record['key'], 'role': raw['role_id'],
            'subject': {'kind': 'entity', 'id': records[person_key]['raw']['organization_id']},
            'scope': {}, 'fact_keys': record['related']['facts'], 'catalog_key': person_key,
            'valid_from': raw['valid_from'], 'valid_until': raw['valid_until'], 'superseded': raw['superseded'],
        })
    for record in records.values():
        if record['kind'] == 'contacts':
            remaining = [key for key in record['related']['facts'] if key not in assigned_facts]
            if not remaining:
                continue
            subject = record['raw']['subject']
            if subject['kind'] == 'person':
                # Contract 2.0 keeps contact details on the person; identity still compares within their company.
                subject = {'kind': 'entity', 'id': records[f"people.{subject['id']}"]['raw']['organization_id']}
            assignments.append({
                'key': record['key'], 'role': record['raw']['assignment'].removeprefix('contact.'),
                'subject': subject, 'scope': record['raw']['scope'],
                'fact_keys': remaining, 'catalog_key': None,
            })
        elif record['kind'] == 'people':
            scoped_facts = defaultdict(list)
            for key in record['related'].get('facts', []):
                if key in assigned_facts:
                    continue
                if facts[key]['raw']['subject'] != {'kind': 'person', 'id': record['id']}:
                    continue
                if not facts[key]['raw']['predicate'].startswith('person.'):
                    continue   # contact bundles (contract 2.0: about the person) are grouped as contacts
                scoped_facts[json.dumps(facts[key]['raw']['scope'], sort_keys=True)].append(key)
            if not scoped_facts and record['related'].get('assignments'):
                continue
            for scope, keys in (scoped_facts or {'{}': []}).items():
                internally_confirmed = any(facts[key]['raw']['evidence'] and any(
                    records[f"sources.{evidence['source_id']}"]['raw'].get('employee_confirmation')
                    for evidence in facts[key]['raw']['evidence']) for key in keys)
                assignments.append({
                    'key': f"{record['key']}.{sha256(scope.encode()).hexdigest()[:10]}",
                    'role': 'unassigned' if directory_enabled and internally_confirmed else 'signer',
                    'subject': {'kind': 'entity', 'id': record['raw']['organization_id']},
                    'scope': json.loads(scope), 'fact_keys': keys,
                    'catalog_key': record['key'],
                })

    by_name = defaultdict(list)
    for assignment in assignments:
        names = values(assignment['fact_keys'], 'name')
        if directory_enabled and assignment['catalog_key']:
            names = [records[assignment['catalog_key']]['title']]
        if not names and assignment['catalog_key'] and not any(
                attribute(key) == 'name' for key in assignment['fact_keys']):
            names = [records[assignment['catalog_key']]['title']]
        normalized = {contact_value_key('name', name) for name in names if name.strip()}
        if len(normalized) != 1:
            add('unclassified', assignment['key'], assignment['role'], assignment['fact_keys'],
                kind='unassigned_contact', assignments=[assignment],
                reason='missing_contact_name' if not normalized else 'conflicting_contact_names')
            continue
        identity = json.dumps(['person', assignment['catalog_key']] if directory_enabled and assignment['catalog_key']
                              else [assignment['subject'], next(iter(normalized))], sort_keys=True)
        by_name[identity].append((assignment, display_person_name(names[0])))

    for identity, items in by_name.items():
        # A matching name is insufficient: require corroborating email or phone.
        clusters = []
        for assignment, name in items:
            identifiers = {(field, contact_value_key(field, value)) for field in ('email', 'phone')
                           for value in values(assignment['fact_keys'], field)
                           if (field == 'email' and '@' in value)
                           or (field == 'phone' and len(contact_value_key(field, value)) >= 5)}
            if assignment['catalog_key']:
                identifiers.add(('person', assignment['catalog_key']))
            matches = [cluster for cluster in clusters if cluster['identifiers'] & identifiers]
            merged = {'items': [(assignment, name)], 'identifiers': identifiers}
            for cluster in matches:
                merged['items'].extend(cluster['items'])
                merged['identifiers'].update(cluster['identifiers'])
                clusters.remove(cluster)
            clusters.append(merged)
        if len(clusters) > 1:
            for assignment, name in items:
                add('unclassified', assignment['key'], name, assignment['fact_keys'],
                    kind='unassigned_contact', assignments=[assignment], reason='identity_unconfirmed')
            continue
        grouped = [assignment for assignment, _ in items]
        catalog_key = next((item['catalog_key'] for item in grouped if item['catalog_key']), None)
        add('employees', identity, display_person_name(records[catalog_key]['title']) if catalog_key else items[0][1],
            [key for assignment in grouped for key in assignment['fact_keys']], kind='employee',
            assignments=grouped, catalog_keys=[item['catalog_key'] for item in grouped if item['catalog_key']])

    # Each topic's browsing section, as stored in Knowledge (absent before contract 1.6.0).
    section_of = {record['id']: record['raw'].get('section') for record in records.values() if record['kind'] == 'topics'}
    grouped_facts = defaultdict(list)
    for key, fact in facts.items():
        if key in owners:
            continue
        predicate = fact['raw']['predicate']
        topics = set(fact['topics'])
        subject = fact['raw']['subject']
        categories = {section_of.get(topic) for topic in topics} - {None}
        if predicate.startswith(('contact.', 'person.')):
            category = 'unclassified'
        elif predicate.startswith('certification.') or 'certifications' in topics:
            category = 'certificates'
        elif subject['kind'] == 'product':
            category = 'product'
        else:
            category = next(iter(categories)) if len(categories) == 1 else 'unclassified'
        if category == 'certificates':
            catalogs = fact['related'].get('certificates', [])
            # Issuer/details facts need not map to a status intent. Keep them
            # with their explicit certificate vocabulary entry for browsing.
            scheme = predicate.split('.')
            catalog_key = f'certificates.{scheme[1]}' if len(scheme) >= 3 else None
            if len(catalogs) == 1:
                group = catalogs[0]
            else:
                group = catalog_key if catalog_key in records else predicate
        elif category == 'product' and subject['kind'] == 'product':
            group = f"products.{subject['id']}"
        elif category == 'company' and subject['kind'] == 'entity':
            group = f"entities.{subject['id']}"
        elif category == 'company' and subject['kind'] == 'site':
            group = f"sites.{subject['id']}"
        else:
            group = f"topics.{fact['topics'][0]}" if len(topics) == 1 else predicate
        grouped_facts[(category, group)].append(key)

    for (category, group), keys in grouped_facts.items():
        reference = records.get(group)
        title = reference['title'] if reference else facts[keys[0]]['title']
        add(category, group, title, keys, topic=reference['id'] if reference and reference['kind'] == 'topics' else None,
            catalog_keys=[group] if reference else [],
            reason='unclear_classification' if category == 'unclassified' else None)

    if set(owners) != set(facts):
        raise ValueError('A knowledge view omitted a stored fact.')
    categories = [{'id': category,
                   'fact_count': sum(len(entry['fact_keys']) for entry in entries if entry['section'] == category),
                   'entry_count': sum(entry['section'] == category for entry in entries)} for category in CATEGORIES]
    return {'entries': entries, 'categories': categories, 'fact_owners': owners, 'fact_count': len(facts)}
