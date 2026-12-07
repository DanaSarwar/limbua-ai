export type EditorIdentity = { name: string }
export type Collection = 'facts' | 'people' | 'sources' | 'products' | 'employee_roles' | 'employee_assignments' | 'intents' | 'certificates'
  | 'certifications' | 'entities' | 'sites' | 'profiles'
export type RecordEdit = { collection: Collection; identifier: string; record: Record<string, unknown> | null; create?: boolean }
export type ChangeRequest = { expected_revision: string; edits: RecordEdit[]; reason: string; approved_for_reuse: boolean; confirmed_deletion?: boolean }
export type ChangePreview = { revision: string; changes: { collection: string; identifier: string; before: Record<string, unknown> | null; after: Record<string, unknown> | null }[] }
export type HistoryEvent = { id: string; timestamp: string; actor_name: string; identity_kind: string; reason: string | null; action: string; revision: string; changes: { collection: Collection; identifier: string; before: Record<string, unknown> | null; after: Record<string, unknown> | null; restricted: boolean }[]; restorable: boolean }
export type HistorySnapshot = { revision: string; history_revision: string; events: HistoryEvent[] }
export type FactRecord = {
  subject: { kind: string; id: string }; predicate: string
  value: { type: string; data: unknown; display: Record<string, string>; unit: string | null }
  scope: Record<string, string[]>; evidence: { source_id: string; locator: string | null; purpose: string }[]
  approval: { status: string; owner: string; verified_on: string | null; review_due: string | null }
  sensitivity: string; valid_from: string | null; valid_until: string | null; notes: string | null
}

export const editableCollections: Collection[] = ['facts', 'people', 'sources', 'products', 'entities', 'certifications']
export const emptyScope = () => ({ respondents: [], manufacturers: [], sites: [], products: [], customers: [], markets: [] })

export function availableSigner(identifier: string, signers: { id: string }[]): string {
  return signers.some(person => person.id === identifier) ? identifier : ''
}

export function localToday(): string {
  const now = new Date()
  return new Date(now.getTime() - now.getTimezoneOffset() * 60_000).toISOString().slice(0, 10)
}

export function draftFact(subject: { kind: string; id: string }, predicate: string, type = 'text'): FactRecord {
  return { subject, predicate, value: { type, data: type === 'boolean' ? false : ['number', 'quantity'].includes(type) ? 0 : type === 'list' ? [] : type === 'object' ? {} : '', display: {}, unit: type === 'quantity' ? '' : null }, scope: emptyScope(), evidence: [{ source_id: '', locator: '', purpose: 'supporting' }], approval: { status: 'needs_review', owner: 'quality', verified_on: null, review_due: null }, sensitivity: 'internal', valid_from: null, valid_until: null, notes: null }
}

export function changeValue(record: Record<string, unknown>, data: unknown): Record<string, unknown> {
  const value = record.value as Record<string, unknown>
  // Old display wording must not hide a new underlying value.
  return { ...record, value: { ...value, data, display: {} } }
}

// Older knowledge contracts use MaintenanceEditor; 1.5.0 uses EmployeeEditor
// and the backend's confirmed responsibility-assignment workflow instead.
export function employeeEdits(identifier: string, name: string, organization: string, fields: { function: string; email: string; phone: string }, source: string, locator: string, approved: boolean): RecordEdit[] {
  const edits: RecordEdit[] = [{ collection: 'people', identifier, create: true, record: { name, organization_id: organization, aliases: [], description: null, active: true } }]
  for (const [field, data] of Object.entries({ name, ...fields })) {
    if (!data.trim()) continue
    const fact = draftFact({ kind: 'person', id: identifier }, `person.${field}`)
    fact.value.data = data.trim()
    fact.evidence = [{ source_id: source, locator, purpose: 'supporting' }]
    fact.approval = { ...fact.approval, status: approved ? 'approved' : 'needs_review', verified_on: approved ? localToday() : null }
    edits.push({ collection: 'facts', identifier: `person.${identifier}.${field}`, create: true, record: fact })
  }
  return edits
}

export function readableChange(record: Record<string, unknown> | null): string {
  if (!record) return '—'
  const value = record.value as { data?: unknown; display?: Record<string, string>; unit?: string | null } | undefined
  return value ? `${typeof value.data === 'object' ? JSON.stringify(value.data) : String(value.data)}${value.unit ? ` ${value.unit}` : ''}${Object.keys(value.display ?? {}).length ? ` · ${Object.values(value.display!).join(' / ')}` : ''}` : String(record.name ?? record.title ?? record.display_name ?? '')
}

// ---- Contract 2.0 identity: the same rule as models/knowledge.py ----
const scopeOrder = ['respondents', 'manufacturers', 'sites', 'products', 'customers', 'markets']

/** ``for-a-b`` from every ID a scope is limited to, in a stable order. */
export function scopeQualifier(scope: Record<string, string[]>): string | null {
  const ids = scopeOrder.flatMap(dimension => [...(scope[dimension] ?? [])].sort())
  return ids.length ? `for-${ids.join('-')}` : null
}

/** What a fact is: subject, meaning and (when limited) its scope. */
export function factBaseId(fact: Pick<FactRecord, 'subject' | 'predicate' | 'scope'>): string {
  const base = `${fact.subject.kind}.${fact.subject.id}.${fact.predicate}`
  const qualifier = scopeQualifier(fact.scope)
  return qualifier ? `${base}.${qualifier}` : base
}

/** The first free ID: the base, then its end date, start date, then ``alt-n``. */
export function variantId(base: string, taken: Set<string>, validFrom?: string | null, validUntil?: string | null): string {
  const candidates = [base, ...(validUntil ? [`${base}.until-${validUntil}`] : []), ...(validFrom ? [`${base}.from-${validFrom}`] : [])]
  const free = candidates.find(candidate => !taken.has(candidate))
  if (free) return free
  let number = 2
  while (taken.has(`${base}.alt-${number}`)) number += 1
  return `${base}.alt-${number}`
}

export type CertificationRecord = {
  scheme: string; holder: { kind: string; id: string }; held: boolean; scope: Record<string, string[]>
  issuer: string | null; certificate_number: string | null; valid_from: string | null; valid_until: string | null
  evidence: { source_id: string; locator: string | null; purpose: string }[]
  approval: { status: string; owner: string; verified_on: string | null; review_due: string | null }
  sensitivity: string; notes: string | null
}

export function draftCertification(holder: { kind: string; id: string } = { kind: 'entity', id: '' }): CertificationRecord {
  return { scheme: '', holder, held: true, scope: emptyScope(), issuer: null, certificate_number: null, valid_from: null, valid_until: null,
    evidence: [{ source_id: '', locator: '', purpose: 'supporting' }], approval: { status: 'needs_review', owner: 'quality', verified_on: null, review_due: null },
    sensitivity: 'internal', notes: null }
}

/** A new record's ID, built from its content (facts and certificates); other kinds keep a typed ID. */
export function automaticId(collection: Collection, record: Record<string, unknown>, existing: Set<string>): string | null {
  if (collection === 'facts') {
    const fact = record as FactRecord
    if (!fact.subject?.id || !fact.predicate) return null
    return variantId(factBaseId(fact), existing, fact.valid_from, fact.valid_until)
  }
  if (collection === 'certifications') {
    const certificate = record as CertificationRecord
    if (!certificate.scheme || !certificate.holder?.id) return null
    return variantId(`${certificate.scheme}.${certificate.holder.kind}.${certificate.holder.id}`, existing, certificate.valid_from, certificate.valid_until)
  }
  return null
}
