export type KnowledgeRecord = {
  key: string
  kind: string
  id: string
  title: string
  subtitle: string
  values: { en: string; de: string } | null
  topics: string[]
  flags: string[]
  related: Record<string, string[]>
  raw: Record<string, unknown>
  source_url: string | null
}

export type KnowledgeSnapshot = {
  revision?: string
  as_of: string
  updated_on: string
  schema_version: string
  records: KnowledgeRecord[]
  entries: KnowledgeEntry[]
  categories: { id: string; fact_count: number; entry_count: number }[]
  fact_owners: Record<string, string>
  fact_count: number
}

export type ContactAssignment = {
  key: string; role: string; subject: { kind: string; id: string }
  scope: Record<string, string[]>; fact_keys: string[]; catalog_key: string | null
  valid_from?: string | null; valid_until?: string | null; superseded?: boolean
}
export type KnowledgeEntry = KnowledgeRecord & { section: string; fact_keys: string[] }
export const categoryIds = ['company', 'employees', 'certificates', 'products', 'quality', 'operations', 'responsibility', 'unclassified']

// A fact on hold (needs_review) is not an employee's task, so it raises no warning.
export const attentionFlags = new Set(['expired', 'expires_soon', 'review_overdue', 'review_soon', 'future', 'evidence_unavailable'])
export const sectionKinds: Record<string, string[]> = {
  facts: ['facts'], employees: ['contacts', 'people'], certificates: ['certificates'],
  products: ['products'], topics: ['topics'], sources: ['sources'],
  organizations: ['entities', 'sites'], customers: ['customers'], markets: ['markets'],
  profiles: ['profiles'], intents: ['intents'], system: ['system'],
  review: ['facts', 'sources', 'contacts'],
  reference: ['entities', 'sites', 'products', 'customers', 'markets', 'people', 'employee_roles', 'employee_assignments', 'certificates', 'topics', 'profiles', 'intents', 'system'],
}

export function isEntry(record: KnowledgeRecord): record is KnowledgeEntry {
  return 'fact_keys' in record
}

export function assignmentsOf(entry: KnowledgeEntry): ContactAssignment[] {
  return (entry.raw.assignments ?? []) as ContactAssignment[]
}

export function assignmentState(assignment: Pick<ContactAssignment, 'valid_from' | 'valid_until' | 'superseded'>, asOf: string): 'current' | 'previous' | 'planned' {
  if (assignment.superseded || (assignment.valid_until && assignment.valid_until < asOf)) return 'previous'
  if (assignment.valid_from && assignment.valid_from > asOf) return 'planned'
  return 'current'
}

export function currentEmployeeFactKeys(entry: KnowledgeEntry, asOf: string): string[] {
  return [...new Set(assignmentsOf(entry).filter(item => assignmentState(item, asOf) === 'current').flatMap(item => item.fact_keys))]
}

export function attributeValues(keys: string[], attribute: string, records: Map<string, KnowledgeRecord>, language: 'en' | 'de') {
  const groups = new Map<string, { value: string | null; factKeys: string[] }>()
  for (const key of keys) {
    const fact = records.get(key)
    const field = String(fact?.raw.predicate ?? '').split('.').at(-1)
    if (!fact || (attribute === 'position' ? !['role', 'function'].includes(field ?? '') : field !== attribute)) continue
    const value = fact.values?.[language] ?? null
    const identity = value === null ? 'restricted' : attribute === 'phone'
      ? telephoneValueKey(value) : value.trim().toLocaleLowerCase()
    const group = groups.get(identity) ?? { value, factKeys: [] }
    group.factKeys.push(key)
    groups.set(identity, group)
  }
  return [...groups.values()]
}

export function telephoneValueKey(value: string): string {
  return value.trim().replace(/^((?:\+|00)\s*\d{1,3})[\s.-]*\(0\)/, '$1')
    .replace(/\D/g, '').replace(/^00/, '')
}

/** Group phone/fax formatting for display; retain every underlying fact. */
export function factValueGroups(facts: KnowledgeRecord[], language: 'en' | 'de') {
  const groups = new Map<string, KnowledgeRecord[]>()
  for (const fact of facts) {
    const value = fact.values?.[language]
    const scope = Object.entries((fact.raw.scope ?? {}) as Record<string, string[]>)
      .sort(([a], [b]) => a.localeCompare(b)).map(([key, ids]) => [key, [...ids].sort()])
    const phone = value == null ? '' : telephoneValueKey(value)
    const identity = phone.length >= 5 && /\.(phone|fax)$/.test(String(fact.raw.predicate))
      ? JSON.stringify([fact.raw.predicate, fact.raw.subject, scope, phone]) : fact.key
    groups.set(identity, [...(groups.get(identity) ?? []), fact])
  }
  return [...groups.values()].map(variants => ({
    variants,
    preferred: variants.find(fact => fact.flags.includes('approved') && !fact.flags.includes('retired'))
      ?? variants.find(fact => !fact.flags.includes('retired')) ?? variants[0],
  }))
}

export function filterEntries(entries: KnowledgeEntry[], records: KnowledgeRecord[], filters: {
  section: string; query: string; topic: string; status: string; customer: string; role: string
}): KnowledgeEntry[] {
  const index = new Map(records.map(record => [record.key, record]))
  return entries.filter(entry => {
    if (filters.section !== 'all' && entry.section !== filters.section) return false
    const assignments = assignmentsOf(entry)
    const scopedKeys = filters.role ? assignments.filter(item => item.role === filters.role).flatMap(item => item.fact_keys) : entry.fact_keys
    if (filters.role && !scopedKeys.length) return false
    const candidates = scopedKeys.map(key => index.get(key)).filter((item): item is KnowledgeRecord => Boolean(item))
    const matched = filterKnowledge(candidates, { ...filters, section: 'facts', query: '', kind: '' })
    const words = filters.query.toLocaleLowerCase().trim().split(/\s+/).filter(Boolean)
    const matchingAssignments = assignments.filter(item => item.fact_keys.some(key => matched.some(fact => fact.key === key)))
    const heading = `${entry.title} ${matchingAssignments.map(item => item.role).join(' ')}`.toLocaleLowerCase()
    // A role+customer filter must match the same assignment, not two unrelated roles.
    const roleAssignments = filters.role ? assignments.filter(item => item.role === filters.role) : assignments
    const searchable = matched.map(item => {
      const linked = (item.related.intents ?? []).map(key => index.get(key))
      return `${item.title} ${item.subtitle} ${Object.values(item.values ?? {}).join(' ')} ${JSON.stringify(item.raw)} ${linked.map(intent => JSON.stringify(intent?.raw.questions ?? '')).join(' ')}`
    }).join(' ').toLocaleLowerCase()
    if (!words.every(word => heading.includes(word) || searchable.includes(word))) return false
    if (!entry.fact_keys.length) return !filters.topic && !filters.status && !filters.customer
    if (!matched.length) return false
    return !filters.role || roleAssignments.some(item => item.fact_keys.some(key => matched.some(fact => fact.key === key)))
  }).sort((a, b) => a.title.localeCompare(b.title) || a.key.localeCompare(b.key))
}

// The "To review" list: certificates and certificate documents a date made out of date, and
// values on hold because their sources disagree (their notes explain the problem). Ordinary
// information stays valid until someone changes it, so it never appears here by date.
export const reviewFlags = ['expired', 'evidence_unavailable', 'review_overdue', 'expires_soon', 'review_soon']

function isOutOfDate(record: KnowledgeRecord): boolean {
  return reviewFlags.some(flag => record.flags.includes(flag)) && !record.flags.includes('retired')
}

/** A current value kept but not used, because its sources disagree. An expired one is history instead.
 *  A certificate's own status fact is decided with its certificate, so only the certificate is listed. */
function isOnHold(record: KnowledgeRecord): boolean {
  if (record.kind === 'facts' && record.related.certification?.length) return false
  return (record.kind === 'facts' || record.kind === 'certifications') && record.flags.includes('needs_review')
    && !record.flags.includes('retired') && !record.flags.includes('expired') && !record.flags.includes('superseded')
}

/** Same standard, same holder: a newer certificate of this kind replaces the old one. */
function sameCertificate(first: KnowledgeRecord, second: KnowledgeRecord): boolean {
  return Boolean(first.raw.scheme) && first.raw.scheme === second.raw.scheme
    && JSON.stringify(first.raw.holder) === JSON.stringify(second.raw.holder)
}

export function reviewItems(records: KnowledgeRecord[]): KnowledgeRecord[] {
  const certificates = records.filter(record => record.kind === 'certifications' && !record.flags.includes('retired'))
  const current = certificates.filter(record => record.flags.includes('approved') && !isOutOfDate(record))
  // A certificate is reviewed once: not again as the document it was read from.
  const coveredDocuments = new Set(certificates.flatMap(record => record.related.sources ?? []))
  const replacedDocuments = new Set(records.filter(record => record.kind === 'sources')
    .flatMap(record => ((record.raw.supersedes ?? []) as string[]).map(id => `sources.${id}`)))
  const needsRenewal = (record: KnowledgeRecord) => {
    if (isOnHold(record)) return true
    if (!isOutOfDate(record)) return false
    if (record.kind === 'certifications') return !current.some(other => other !== record && sameCertificate(other, record))
    if (record.kind === 'sources') return !coveredDocuments.has(record.key) && !replacedDocuments.has(record.key)
    return false
  }
  // Date problems first, then values on hold.
  const urgency = (record: KnowledgeRecord) => {
    const flag = reviewFlags.findIndex(item => record.flags.includes(item))
    return flag >= 0 ? flag : reviewFlags.length
  }
  return records.filter(needsRenewal)
    .sort((left, right) => urgency(left) - urgency(right) || left.title.localeCompare(right.title) || left.key.localeCompare(right.key))
}

/** A warning colour for an out-of-date certificate or document. Facts never need one: they are never on To review. */
export function needsAttention(record: KnowledgeRecord): boolean {
  return record.kind !== 'facts' && record.flags.some(flag => attentionFlags.has(flag))
}

/** How many To review items belong to each company, site or product, so every "to review" count matches the list. */
export function reviewCountsBySubject(items: KnowledgeRecord[]): Map<string, number> {
  const counts = new Map<string, number>()
  for (const item of items) for (const subject of item.related.subject ?? []) counts.set(subject, (counts.get(subject) ?? 0) + 1)
  return counts
}

export function filterKnowledge(records: KnowledgeRecord[], filters: {
  section: string; query: string; topic: string; status: string; customer: string; kind: string
}): KnowledgeRecord[] {
  const words = filters.query.toLocaleLowerCase().trim().split(/\s+/).filter(Boolean)
  const index = new Map(records.map(record => [record.key, record]))
  return records.filter(record => {
    if (sectionKinds[filters.section] && !sectionKinds[filters.section].includes(record.kind)) return false
    if (filters.kind && record.kind !== filters.kind) return false
    if (filters.topic && !record.topics.includes(filters.topic)) return false
    if (filters.status === 'attention' ? !needsAttention(record) : filters.status && !record.flags.includes(filters.status)) return false
    const customers = (record.raw.scope as { customers?: string[] } | undefined)?.customers ?? []
    if (filters.customer === 'general' ? customers.length > 0 : filters.customer && !customers.includes(filters.customer)) return false
    // Follow only one link level: contact emails and known question wording
    // should be searchable without recursively mixing unrelated record scopes.
    const linked = Object.values(record.related).flat().map(key => index.get(key)).filter(Boolean)
    const references = linked.map(item => `${item!.title} ${Object.values(item!.values ?? {}).join(' ')} ${JSON.stringify(item!.raw.questions ?? '')}`).join(' ')
    const text = `${record.title} ${record.subtitle} ${record.id} ${JSON.stringify(record.raw)} ${Object.values(record.values ?? {}).join(' ')} ${references}`.toLocaleLowerCase()
    return words.every(word => text.includes(word))
  }).sort((left, right) => left.title.localeCompare(right.title) || left.key.localeCompare(right.key))
}

/** The one status worth a badge. An entry is not "restricted" because one of its values is protected. */
export function primaryFlag(record: KnowledgeRecord, entry = false): string | undefined {
  const order = [...(entry ? [] : ['restricted']), 'retired', 'needs_review', 'expired', 'review_overdue', 'evidence_unavailable', 'future', 'expires_soon', 'review_soon', 'file_unavailable', 'superseded', 'inactive', 'approved']
  return order.find(flag => record.flags.includes(flag))
}

/** Current documents with an expiry date: the expired ones, and the next ones to expire. */
export function validityItems(records: KnowledgeRecord[], asOf: string, limit = 5) {
  const day = 24 * 60 * 60 * 1000
  const dated = records
    .filter(record => record.kind === 'sources' && typeof record.raw.valid_until === 'string'
      && !record.flags.some(flag => flag === 'superseded' || flag === 'retired'))
    .map(record => {
      const validUntil = record.raw.valid_until as string
      return { record, validUntil, daysLeft: Math.round((Date.parse(validUntil) - Date.parse(asOf)) / day) }
    })
    .sort((left, right) => left.validUntil.localeCompare(right.validUntil) || left.record.title.localeCompare(right.record.title))
  // Expired documents are counted, not listed: they already sit in "To review".
  return { expired: dated.filter(item => item.daysLeft < 0), upcoming: dated.filter(item => item.daysLeft >= 0).slice(0, limit) }
}


// ---- Knowledge screen v2: subjects, sections and the review queue (contract 1.6.0) ----

/** The fixed reading order of sections, as stored on each topic in Knowledge. */
export const sections = ['company', 'certificates', 'quality', 'hygiene', 'allergens', 'product', 'operations', 'responsibility'] as const
export type Section = typeof sections[number]
export type SubjectKind = 'entities' | 'sites' | 'products'

/** The section of a fact: the section of its (first) topic. */
export function factSection(fact: KnowledgeRecord, records: Map<string, KnowledgeRecord>): Section {
  const stored = records.get(`topics.${fact.topics[0]}`)?.raw.section
  return (sections as readonly string[]).includes(String(stored)) ? stored as Section : 'company'
}

/** Contact facts (names, phones, emails of people) belong to People, not to a company profile. */
export function isContactFact(fact: KnowledgeRecord): boolean {
  return /^(contact|person)\./.test(String(fact.raw.predicate ?? ''))
}

/** Every company, site or product with its own current facts (retired facts are history, not shown). */
export function subjectFacts(records: Map<string, KnowledgeRecord>): Map<string, KnowledgeRecord[]> {
  const bySubject = new Map<string, KnowledgeRecord[]>()
  for (const fact of records.values()) {
    if (fact.kind !== 'facts' || fact.flags.includes('retired') || isContactFact(fact)) continue
    const subject = fact.related.subject?.[0]
    if (subject) bySubject.set(subject, [...(bySubject.get(subject) ?? []), fact])
  }
  return bySubject
}

export type ProfileTopic = { topic: string; facts: KnowledgeRecord[] }
export type ProfileSection = { section: Section; topics: ProfileTopic[]; count: number; attention: number }

/** A profile page: sections in their fixed order, topics inside each, facts by title. */
export function profileSections(facts: KnowledgeRecord[], records: Map<string, KnowledgeRecord>): ProfileSection[] {
  const grouped = new Map<Section, Map<string, KnowledgeRecord[]>>()
  for (const fact of facts) {
    const section = factSection(fact, records)
    const topics = grouped.get(section) ?? new Map<string, KnowledgeRecord[]>()
    const topic = fact.topics[0] ?? 'other'
    topics.set(topic, [...(topics.get(topic) ?? []), fact])
    grouped.set(section, topics)
  }
  return sections.filter(section => grouped.has(section)).map(section => {
    const topics = [...grouped.get(section)!].map(([topic, items]) => ({ topic, facts: [...items].sort((a, b) => a.title.localeCompare(b.title) || a.key.localeCompare(b.key)) }))
      .sort((a, b) => (records.get(`topics.${a.topic}`)?.title ?? a.topic).localeCompare(records.get(`topics.${b.topic}`)?.title ?? b.topic))
    const all = topics.flatMap(item => item.facts)
    return { section, topics, count: all.length, attention: all.filter(needsAttention).length }
  })
}

const scopeCollections: Record<string, string> = { respondents: 'entities', manufacturers: 'entities', sites: 'sites', products: 'products', customers: 'customers', markets: 'markets' }

/** Names of everything a fact is limited to ("only for Muster Rösterei", "only for Excelso EP"). */
export function scopeNames(fact: KnowledgeRecord, records: Map<string, KnowledgeRecord>): string[] {
  const scope = (fact.raw.scope ?? {}) as Record<string, string[]>
  return Object.entries(scope).flatMap(([kind, ids]) => ids.map(id => records.get(`${scopeCollections[kind] ?? kind}.${id}`)?.title ?? id))
}

/** The plain-language reason a record is on the review list (a label key). */
export function reviewReason(record: KnowledgeRecord): string | undefined {
  const reasons: Record<string, string> = { expired: 'reasonExpired', evidence_unavailable: 'reasonEvidence', review_overdue: 'reasonOverdue',
    expires_soon: 'reasonExpiresSoon', review_soon: 'reasonReviewSoon' }
  const flag = reviewFlags.find(item => record.flags.includes(item))
  if (flag) return reasons[flag]
  return isOnHold(record) ? 'reasonUnclear' : undefined
}

/** The stored fact after a person said it no longer holds: kept as history, never used for answers. */
export function retiredFact(raw: Record<string, unknown>): Record<string, unknown> {
  return { ...raw, approval: { ...(raw.approval as object), status: 'retired' } }
}

/** Search across names and current facts; subjects first, then at most `limit` facts. */
export function searchKnowledge(query: string, records: Map<string, KnowledgeRecord>, limit = 40) {
  const words = query.toLocaleLowerCase().trim().split(/\s+/).filter(Boolean)
  if (!words.length) return { subjects: [] as KnowledgeRecord[], facts: [] as KnowledgeRecord[] }
  const matches = (text: string) => words.every(word => text.toLocaleLowerCase().includes(word))
  const subjects = [...records.values()].filter(record => ['entities', 'sites', 'products', 'sources', 'certifications'].includes(record.kind)
    && matches(`${record.title} ${record.subtitle} ${JSON.stringify(record.raw.aliases ?? [])}`))
  const facts = [...records.values()].filter(record => record.kind === 'facts' && !record.flags.includes('retired') && !isContactFact(record)
    && matches(`${record.title} ${record.subtitle} ${Object.values(record.values ?? {}).join(' ')}`))
  return { subjects: subjects.slice(0, 8), facts: facts.slice(0, limit) }
}
