import { useState } from 'react'
import { previewEmployeeArchive, previewKnowledgeChange, saveKnowledgeChange } from '../api'
import type { Language } from '../i18n'
import { formatDayFirst } from '../format'
import type { KnowledgeRecord, KnowledgeSnapshot } from '../knowledge/model'
import { adminLabel, type AdminMessage } from './labels'
import { automaticId, draftCertification, draftFact, employeeEdits, readableChange, type EditorIdentity, type ChangePreview, type ChangeRequest, type Collection } from './model'
import { CatalogForm, CertificationForm, FactForm, SourceForm } from './RecordForms'
import EditorFrame, { EditorSection } from './EditorFrame'
import { employeeLabel } from './employeeLabels'
import { functionLabel, knowledgeLabel } from '../knowledge/labels'

export type EditorKind = 'facts' | 'people' | 'sources' | 'products' | 'entities' | 'certifications' | 'employee' | 'archive'
type Props = { kind: EditorKind; record: KnowledgeRecord | null; snapshot: KnowledgeSnapshot; session: EditorIdentity; language: Language; savingAvailable: boolean; onClose: () => void; onSaved: () => void
  /** For a new fact: the company, site or product it is about (the opened entry). */
  subject?: { kind: string; id: string } }

function initialRecord(kind: EditorKind, record: KnowledgeRecord | null, subject?: { kind: string; id: string }): Record<string, unknown> {
  if (record) return structuredClone(record.raw)
  if (kind === 'facts') return draftFact(subject ?? { kind: 'entity', id: '' }, '')
  if (kind === 'certifications') return draftCertification(subject && ['entity', 'site'].includes(subject.kind) ? subject : undefined)
  if (kind === 'sources') return { title: '', kind: 'company_record', authority: 'primary', locator: '', issuer: null, revision: null, issued_on: null, valid_until: null, captured_on: null, file_hash_sha256: null, supersedes: [], confidentiality: 'internal', notes: null }
  if (kind === 'products') return { name: '', aliases: [], description: null, parent_id: null, default_manufacturer: null, default_site: null, approved_manufacturers: [], approved_sites: [] }
  if (kind === 'entities') return { name: '', aliases: [], description: null, entity_type: 'legal_entity' }
  return { name: '', organization_id: '', aliases: [], description: null, active: true }
}

export function RecordSummary({ record, language, titles = {} }: { record: Record<string, unknown> | null; language: Language; titles?: Record<string, string> }) {
  const t = (key: AdminMessage) => adminLabel(language, key)
  if (!record) return <span>—</span>
  const approval = record.approval as { status: 'approved' | 'needs_review' | 'retired'; verified_on: string | null; review_due: string | null } | undefined
  const scope = record.scope as Record<string, string[]> | undefined
  const evidence = record.evidence as { source_id: string; locator: string | null; purpose: string }[] | undefined
  const dates = [['valid_from', 'validFrom'], ['valid_until', 'validUntil'], ['issued_on', 'issuedOn'], ['captured_on', 'capturedOn']] as const
  return <div className="maintenance-record-summary">
    <p>{readableChange(record)}</p>
    {record.file_hash_sha256 ? <p><strong>{knowledgeLabel(language, 'file_hash_sha256')}:</strong> <code>{String(record.file_hash_sha256)}</code></p> : null}
    {record.person_id ? <p>{titles[`people.${record.person_id}`] ?? String(record.person_id)} · {titles[`employee_roles.${record.role_id}`] ?? functionLabel(language, String(record.role_id))}{record.superseded ? ` · ${employeeLabel(language, 'superseded')}` : ''}</p> : null}
    {record.employee_confirmation ? (() => { const confirmation = record.employee_confirmation as { actor_name: string; recorded_at: string; explanation: string }; return <p>{confirmation.actor_name} · {new Date(confirmation.recorded_at).toLocaleString(language === 'de' ? 'de-DE' : 'en-GB')}<br />{confirmation.explanation}</p> })() : null}
    {approval && <p><strong>{t('status')}:</strong> {t(approval.status === 'needs_review' ? 'needsReview' : approval.status)}{approval.verified_on && <> · {t('verifiedOn')}: {formatDayFirst(approval.verified_on)}</>}{approval.review_due && <> · {t('reviewDue')}: {formatDayFirst(approval.review_due)}</>}</p>}
    {dates.filter(([key]) => record[key]).map(([key, label]) => <p key={key}><strong>{t(label)}:</strong> {formatDayFirst(String(record[key]))}</p>)}
    {scope && <p><strong>{t('scope')}:</strong> {Object.entries(scope).filter(([, ids]) => ids.length).map(([key, ids]) => `${t(key as AdminMessage)}: ${ids.join(', ')}`).join(' · ') || t('unrestrictedScope')}</p>}
    {evidence?.map((item, index) => <p key={index}><strong>{t(item.purpose === 'historical' ? 'historical' : 'supporting')}:</strong> {titles[`sources.${item.source_id}`] ?? item.source_id} · {item.locator ?? '—'}</p>)}
    {'active' in record && <p><strong>{t('active')}:</strong> {record.active ? (language === 'de' ? 'Ja' : 'Yes') : (language === 'de' ? 'Nein' : 'No')}</p>}
    {record.description ? <p>{String(record.description)}</p> : null}
    {record.notes ? <p>{String(record.notes)}</p> : null}
  </div>
}

/** The exact change the server will save: one card per record, before and after side by side. */
export function ChangeComparison({ preview, language, records = [] }: { preview: ChangePreview; language: Language; records?: KnowledgeRecord[] }) {
  const t = (key: AdminMessage) => adminLabel(language, key)
  const titles = Object.fromEntries(records.map(record => [record.key, record.title]))
  for (const change of preview.changes) { const record = change.after ?? change.before; if (record?.name || record?.title) titles[`${change.collection}.${change.identifier}`] = String(record.name ?? record.title) }
  const visible = preview.changes.filter(change => change.collection !== 'intents')
  const nameOf = (change: ChangePreview['changes'][number]) => titles[`${change.collection}.${change.identifier}`] ?? (change.collection === 'employee_assignments'
    ? `${titles[`people.${(change.after ?? change.before)?.person_id}`] ?? ''} · ${titles[`employee_roles.${(change.after ?? change.before)?.role_id}`] ?? functionLabel(language, String((change.after ?? change.before)?.role_id))}`
    : String((change.after ?? change.before)?.predicate ?? change.identifier))
  return <div className="change-list" aria-label={t('change')}>
    {visible.map(change => <article className="change-card" key={`${change.collection}.${change.identifier}`}>
      <header><strong>{nameOf(change)}</strong><span className={`chip ${change.before ? change.after ? 'info' : 'danger' : 'ok'}`}>
        {change.before ? change.after ? t('change') : employeeLabel(language, 'deleteRecord') : t('after')}</span></header>
      <div className="change-columns">
        <div><h4>{t('before')}</h4><RecordSummary record={change.before} language={language} titles={titles} /></div>
        <div><h4>{t('after')}</h4><RecordSummary record={change.after} language={language} titles={titles} /></div>
      </div>
      <details><summary>{t('technical')}</summary><div className="maintenance-grid"><pre>{JSON.stringify(change.before, null, 2)}</pre><pre>{JSON.stringify(change.after, null, 2)}</pre></div></details>
    </article>)}
    {visible.length !== preview.changes.length && <details><summary>{t('technical')} · {language === 'de' ? 'Kontaktformulierungen' : 'Contact wording'}</summary><pre>{JSON.stringify(preview.changes.filter(change => change.collection === 'intents'), null, 2)}</pre></details>}
  </div>
}

export default function MaintenanceEditor({ kind, record, snapshot, session, language, savingAvailable, onClose, onSaved, subject }: Props) {
  const t = (key: AdminMessage) => adminLabel(language, key)
  const [draft, setDraft] = useState(() => initialRecord(kind, record, subject))
  const [baseRevision] = useState(snapshot.revision)
  const [identifier, setIdentifier] = useState(record?.id ?? '')
  const [reason, setReason] = useState('')
  const [approved, setApproved] = useState(false)
  const [employeeFields, setEmployeeFields] = useState({ function: '', email: '', phone: '' })
  const [source, setSource] = useState('')
  const [locator, setLocator] = useState('')
  const [preview, setPreview] = useState<ChangePreview | null>(null)
  const [reviewedRequest, setReviewedRequest] = useState<ChangeRequest | null>(null)
  const [working, setWorking] = useState(false)
  const [error, setError] = useState('')
  // Contract 2.0: a new fact or certificate is named after what it is; nobody types its ID.
  const generated = !record && (kind === 'facts' || kind === 'certifications')
    ? automaticId(kind, draft, new Set(snapshot.records.filter(item => item.kind === kind).map(item => item.id))) : null

  function changed(update: () => void) { update(); setPreview(null); setReviewedRequest(null); setError('') }
  const setRecord = (value: Record<string, unknown>) => changed(() => setDraft(value))
  async function reviewChange() {
    if (!baseRevision) return
    setWorking(true); setError('')
    try {
      if (kind === 'archive' && record) {
        const response = await previewEmployeeArchive(record.key, baseRevision, reason, session)
        setPreview(response); setReviewedRequest(response.request)
      } else {
        const edits = kind === 'employee' ? employeeEdits(identifier, String(draft.name), String(draft.organization_id), employeeFields, source, locator, approved)
          : [{ collection: kind as Collection, identifier: generated ?? identifier, record: draft, create: !record }]
        const request = { expected_revision: baseRevision, edits, reason, approved_for_reuse: approved }
        setPreview(await previewKnowledgeChange(request, session)); setReviewedRequest(request)
      }
    } catch (cause) { setError(cause instanceof Error ? cause.message : t('failed')) }
    finally { setWorking(false) }
  }
  async function save() {
    if (!reviewedRequest) return
    setWorking(true); setError('')
    try { await saveKnowledgeChange(reviewedRequest, session); onSaved() }
    catch (cause) { setError(cause instanceof Error ? cause.message : t('failed')) }
    finally { setWorking(false) }
  }
  const formProps = { record: draft, setRecord, language, snapshot, existing: Boolean(record) }
  const canCheck = Boolean(reason.trim()) && !(!record && (kind === 'facts' || kind === 'certifications') && generated === null)
  return <EditorFrame language={language} checking={Boolean(preview)} working={working} error={error} canCheck={canCheck}
    onCheck={() => void reviewChange()} onBack={() => { setPreview(null); setReviewedRequest(null) }} onSave={() => void save()}
    saveDisabled={!savingAvailable || !reviewedRequest}
    check={<>{preview && <ChangeComparison preview={preview} language={language} records={snapshot.records} />}
      {!savingAvailable && <p className="notice warning">{t('savingUnavailable')}</p>}</>}>
    {kind === 'archive' ? <EditorSection title={record?.title ?? ''}><p className="field-help">{t('archiveHelp')}</p></EditorSection> : <>
      {generated !== null && <p className="editor-id"><span>{t('automaticId')}</span><code>{generated}</code></p>}
      {!record && kind !== 'facts' && kind !== 'certifications' && <label className="field"><span>{t('identifier')}</span><input value={identifier} onChange={event => changed(() => setIdentifier(event.target.value))} placeholder={({ entities: 'example_company', products: 'example_product', sources: 'example_source', facts: 'example_fact' } as Record<string, string>)[kind] ?? 'example_person'} /><small>{t('identifierHelp')}</small></label>}
      {kind === 'facts' ? <FactForm {...formProps} /> : kind === 'certifications' ? <CertificationForm {...formProps} /> : kind === 'sources' ? <SourceForm {...formProps} /> : <CatalogForm {...formProps} />}
      {kind === 'entities' && <p className="field-help">{t('companyHelp')}</p>}
      {kind === 'employee' && <EditorSection title={t('sectionIdentity')} help={t('employeeHelp')}>
        <div className="maintenance-grid">{(['function', 'email', 'phone'] as const).map(field => <label className="field" key={field}><span>{t(field === 'function' ? 'position' : field)}</span><input value={employeeFields[field]} onChange={event => changed(() => setEmployeeFields({ ...employeeFields, [field]: event.target.value }))} /></label>)}</div>
        <label className="field"><span>{t('source')}</span><select value={source} onChange={event => changed(() => setSource(event.target.value))}><option value="">—</option>{snapshot.records.filter(item => item.kind === 'sources' && !item.flags.includes('restricted')).map(item => <option key={item.key} value={item.id}>{item.title}</option>)}</select></label>
        <label className="field"><span>{t('locator')}</span><input value={locator} onChange={event => changed(() => setLocator(event.target.value))} /></label>
      </EditorSection>}
    </>}
    <EditorSection title={t('sectionWhy')}>
      <label className="field"><span>{t('reason')} <span className="required">*</span></span><textarea value={reason} maxLength={2000} placeholder={t('reasonPlaceholder')} onChange={event => changed(() => setReason(event.target.value))} /></label>
      {(kind === 'facts' || kind === 'certifications' || kind === 'employee' || kind === 'entities') && <label className="editor-confirm"><input type="checkbox" checked={approved} onChange={event => changed(() => setApproved(event.target.checked))} /><span>{t('approval')}</span></label>}
    </EditorSection>
  </EditorFrame>
}
