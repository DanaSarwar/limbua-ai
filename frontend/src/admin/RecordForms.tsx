import type { Language } from '../i18n'
import type { KnowledgeSnapshot } from '../knowledge/model'
import { knowledgeLabel } from '../knowledge/labels'
import { screenLabel, type ScreenLabel } from '../knowledge/screenLabels'
import ChooseMany from '../ui/ChooseMany'
import Icon from '../ui/Icon'
import { EditorSection } from './EditorFrame'
import { adminLabel, type AdminMessage } from './labels'
import { changeValue, localToday, type CertificationRecord, type FactRecord } from './model'

type Props = { record: Record<string, unknown>; setRecord: (value: Record<string, unknown>) => void; language: Language; snapshot: KnowledgeSnapshot; existing: boolean }

const owners = ['quality', 'regulatory', 'commercial', 'finance', 'management'] as const
const documentKinds = ['company_record', 'filled_questionnaire', 'product_specification', 'customer_specification', 'certificate', 'declaration', 'process_document', 'internal_approval']
const authorities = ['primary', 'supporting', 'customer_specific'] as const

/** The options of one scope dimension (respondents and manufacturers are companies). */
function scopeOptions(snapshot: KnowledgeSnapshot, dimension: string) {
  const kind = ['respondents', 'manufacturers'].includes(dimension) ? 'entities' : dimension
  return snapshot.records.filter(item => item.kind === kind).map(item => ({ id: item.id, label: item.title }))
}

export function FactForm({ record, setRecord, language, snapshot, existing }: Props) {
  const fact = record as FactRecord
  const t = (key: AdminMessage) => adminLabel(language, key)
  const change = (key: keyof FactRecord, value: unknown) => setRecord({ ...fact, [key]: value })
  const subjects = snapshot.records.filter(item => ['entities', 'sites', 'products', 'people', 'customers', 'markets'].includes(item.kind))
  const meanings = snapshot.records.filter(item => item.kind === 'intents')
  const catalogKinds: Record<string, string> = { entities: 'entity', sites: 'site', products: 'product', people: 'person', customers: 'customer', markets: 'market' }
  const setData = (data: unknown) => setRecord(changeValue(record, data))
  const typeLabel = t(`type_${fact.value.type}` as AdminMessage) ?? fact.value.type
  return <>
    <EditorSection title={t('sectionWhat')}>
      <div className="maintenance-grid">
        <label className="field"><span>{t('subject')}</span><select disabled={existing} value={`${fact.subject.kind}.${fact.subject.id}`} onChange={event => {
          const item = subjects.find(item => `${catalogKinds[item.kind]}.${item.id}` === event.target.value)
          if (item) change('subject', { kind: catalogKinds[item.kind], id: item.id })
        }}><option value="">—</option>{subjects.map(item => <option key={item.key} value={`${catalogKinds[item.kind]}.${item.id}`}>{item.title}</option>)}</select></label>
        <label className="field"><span>{t('meaning')}</span><select disabled={existing} value={fact.predicate} onChange={event => {
          const intent = meanings.find(item => (item.raw.selector as { predicate: string }).predicate === event.target.value)
          const responseType = String(intent?.raw.response_type ?? 'text')
          const type = responseType === 'choice' ? 'enum' : responseType
          setRecord({ ...fact, predicate: event.target.value, value: { type, data: type === 'boolean' ? false : ['number', 'quantity'].includes(type) ? 0 : type === 'list' ? [] : type === 'object' ? {} : '', display: {}, unit: type === 'quantity' ? '' : null } })
        }}><option value="">—</option>{meanings.filter((item, index, all) => all.findIndex(other => (other.raw.selector as { predicate: string }).predicate === (item.raw.selector as { predicate: string }).predicate) === index).map(item => <option key={item.key} value={(item.raw.selector as { predicate: string }).predicate}>{item.title}</option>)}</select></label>
      </div>
      <label className="field"><span>{t('value')} <small>({typeLabel})</small></span>
        {fact.value.type === 'boolean' ? <select value={String(fact.value.data)} onChange={event => setData(event.target.value === 'true')}><option value="true">{language === 'de' ? 'Ja' : 'Yes'}</option><option value="false">{language === 'de' ? 'Nein' : 'No'}</option></select>
          : ['number', 'quantity'].includes(fact.value.type) ? <input type="number" step="any" value={String(fact.value.data)} onChange={event => setData(event.target.value === '' ? '' : Number(event.target.value))} />
          : fact.value.type === 'date' ? <input type="date" value={String(fact.value.data)} onChange={event => setData(event.target.value)} />
          : fact.value.type === 'list' && Array.isArray(fact.value.data) && fact.value.data.every(item => typeof item === 'string') ? <textarea value={fact.value.data.join('\n')} onChange={event => setData(event.target.value.split('\n').filter(item => item.trim()))} />
          : ['text', 'enum'].includes(fact.value.type) ? <textarea value={String(fact.value.data)} onChange={event => setData(event.target.value)} />
          : <small>{t('complexHelp')}</small>}
        {['text', 'enum', 'list'].includes(fact.value.type) && <small>{t('clearDisplay')}</small>}
      </label>
      {fact.value.type === 'quantity' && <label className="field"><span>{t('unit')}</span><input value={fact.value.unit ?? ''} onChange={event => change('value', { ...fact.value, unit: event.target.value })} /></label>}
      <details open={Boolean(fact.value.display.en || fact.value.display.de)}><summary>{t('wordingOptional')}</summary>
        <p className="field-help">{t('wordingHelp')}</p>
        <div className="maintenance-grid">{(['en', 'de'] as const).map(code => <label className="field" key={code}><span>{t(code === 'en' ? 'displayEn' : 'displayDe')}</span><textarea value={fact.value.display[code] ?? ''} onChange={event => {
          const display = { ...fact.value.display }; if (event.target.value) display[code] = event.target.value; else delete display[code]
          change('value', { ...fact.value, display })
        }} /></label>)}</div>
      </details>
    </EditorSection>
    <EditorSection title={t('sectionApplies')} help={t('scopeHelp')}>
      <div className="maintenance-grid">{Object.entries(fact.scope).map(([dimension, ids]) => <ChooseMany key={dimension} label={t(dimension as AdminMessage)}
        options={scopeOptions(snapshot, dimension)} value={ids} emptyText={t('everywhere')} searchText={t('searchOptions')}
        disabled={existing && fact.predicate.startsWith('contact.')} onChange={value => change('scope', { ...fact.scope, [dimension]: value })} />)}</div>
    </EditorSection>
    <EvidenceFields evidence={fact.evidence} onChange={value => change('evidence', value)} snapshot={snapshot} language={language} />
    <ApprovalFields record={fact} onChange={(key, value) => change(key as keyof FactRecord, value)} language={language}
      withUpdateDate={fact.predicate.startsWith('certification.')} />
    <label className="field"><span>{t('notes')}</span><textarea value={fact.notes ?? ''} onChange={event => change('notes', event.target.value || null)} /><small>{t('draftHelp')}</small></label>
  </>
}

export function CatalogForm({ record, setRecord, language, snapshot, existing }: Props) {
  const t = (key: AdminMessage) => adminLabel(language, key)
  const change = (key: string, value: unknown) => setRecord({ ...record, [key]: value })
  return <EditorSection title={t('sectionIdentity')}>
    <label className="field"><span>{t('organization_id' in record ? 'personName' : 'entity_type' in record ? 'companyName' : 'productName')}</span><input disabled={existing && 'organization_id' in record} value={String(record.name ?? '')} onChange={event => change('name', event.target.value)} />
      {existing && 'organization_id' in record && <small>{t('identityHelp')}</small>}</label>
    {'organization_id' in record && <label className="field"><span>{t('organization')}</span><select disabled={existing} value={String(record.organization_id ?? '')} onChange={event => change('organization_id', event.target.value)}><option value="">—</option>{snapshot.records.filter(item => item.kind === 'entities').map(item => <option key={item.key} value={item.id}>{item.title}</option>)}</select></label>}
    <label className="field"><span>{t('aliases')}</span><textarea value={(record.aliases as string[] ?? []).join('\n')} onChange={event => change('aliases', event.target.value.split('\n').filter(item => item.trim()))} /></label>
    <label className="field"><span>{t('description')}</span><textarea value={String(record.description ?? '')} onChange={event => change('description', event.target.value || null)} /></label>
  </EditorSection>
}

export function SourceForm({ record, setRecord, language, existing }: Props) {
  const t = (key: AdminMessage) => adminLabel(language, key)
  const change = (key: string, value: unknown) => setRecord({ ...record, [key]: value })
  return <>
    <EditorSection title={t('sectionIdentity')} help={t('sourceHelp')}>
      {(['title', 'locator', 'issuer', 'revision'] as const).map(key => <label className="field" key={key}><span>{t(({ title: 'sourceTitle', locator: 'sourceFile', issuer: 'issuer', revision: 'revision' } as const)[key])}</span><input disabled={existing && key !== 'title'} value={String(record[key] ?? '')} onChange={event => change(key, event.target.value || (['title', 'locator'].includes(key) ? '' : null))} /></label>)}
      <div className="maintenance-grid">
        <label className="field"><span>{t('sourceKind')}</span><select value={String(record.kind)} onChange={event => change('kind', event.target.value)}>{documentKinds.map(value => <option key={value} value={value}>{knowledgeLabel(language, value)}</option>)}</select></label>
        <label className="field"><span>{t('authority')}</span><select value={String(record.authority)} onChange={event => change('authority', event.target.value)}>{authorities.map(value => <option key={value} value={value}>{t(`authority_${value}` as AdminMessage)}</option>)}</select></label>
      </div>
    </EditorSection>
    <EditorSection title={t('sectionDates')} help={t('sourceDateHelp')}>
      <div className="maintenance-grid">{(['issued_on', 'valid_until', 'captured_on'] as const).map(key => <label className="field" key={key}><span>{t(({ issued_on: 'issuedOn', valid_until: 'validUntil', captured_on: 'capturedOn' } as const)[key])}</span><input disabled={existing && key !== 'captured_on'} type="date" value={String(record[key] ?? '')} onChange={event => change(key, event.target.value || null)} /></label>)}</div>
    </EditorSection>
    <label className="field"><span>{t('notes')}</span><textarea value={String(record.notes ?? '')} onChange={event => change('notes', event.target.value || null)} /></label>
  </>
}

type Evidence = FactRecord['evidence']

/** Sources and page locators; shared by facts and certificates. */
function EvidenceFields({ evidence, onChange, snapshot, language }: { evidence: Evidence; onChange: (value: Evidence) => void; snapshot: KnowledgeSnapshot; language: Language }) {
  const t = (key: AdminMessage) => adminLabel(language, key)
  const sourceRecords = snapshot.records.filter(item => item.kind === 'sources' && !item.flags.includes('restricted'))
  const set = (index: number, update: Partial<Evidence[number]>) => onChange(evidence.map((row, rowIndex) => rowIndex === index ? { ...row, ...update } : row))
  return <EditorSection title={t('evidence')}>
    {evidence.map((item, index) => <div className="editor-row" key={index}>
      <label className="field"><span>{t('source')}</span><select value={item.source_id} onChange={event => set(index, { source_id: event.target.value })}><option value="">—</option>{sourceRecords.map(source => <option value={source.id} key={source.key}>{source.title}</option>)}</select></label>
      <label className="field"><span>{t('locator')}</span><input value={item.locator ?? ''} onChange={event => set(index, { locator: event.target.value })} /></label>
      <label className="field"><span>{t('purpose')}</span><select value={item.purpose} onChange={event => set(index, { purpose: event.target.value })}><option value="supporting">{t('supporting')}</option><option value="historical">{t('historical')}</option></select></label>
      <button type="button" className="icon-button" aria-label={t('remove')} title={t('remove')} disabled={evidence.length === 1} onClick={() => onChange(evidence.filter((_, rowIndex) => rowIndex !== index))}><Icon name="trash" size={16} /></button>
    </div>)}
    <button type="button" className="text-button" onClick={() => onChange([...evidence, { source_id: '', locator: '', purpose: 'supporting' }])}><Icon name="plus" size={15} />{t('addEvidence')}</button>
  </EditorSection>
}

type Approvable = Pick<FactRecord, 'approval' | 'valid_from' | 'valid_until'>

/** Status, owner and validity; shared by facts and certificates. Only certificates have an update date. */
function ApprovalFields({ record, onChange, language, withUpdateDate = false }: { record: Approvable; onChange: (key: 'approval' | 'valid_from' | 'valid_until', value: unknown) => void; language: Language; withUpdateDate?: boolean }) {
  const t = (key: AdminMessage) => adminLabel(language, key)
  const approval = record.approval
  return <EditorSection title={t('sectionDates')}>
    <div className="maintenance-grid">
      <label className="field"><span>{t('status')}</span><select value={approval.status} onChange={event => onChange('approval', { ...approval, status: event.target.value, verified_on: event.target.value === 'approved' ? approval.verified_on ?? localToday() : approval.verified_on })}>{[['approved', 'approved'], ['needs_review', 'needsReview'], ['retired', 'retired']].map(([value, label]) => <option value={value} key={value}>{t(label as AdminMessage)}</option>)}</select></label>
      <label className="field"><span>{t('owner')}</span><select value={approval.owner} onChange={event => onChange('approval', { ...approval, owner: event.target.value })}>{owners.map(item => <option key={item} value={item}>{screenLabel(language, `owner_${item}` as ScreenLabel)}</option>)}</select></label>
      {(['valid_from', 'valid_until', 'verified_on', ...(withUpdateDate ? ['review_due'] as const : [])] as const).map(key => <label className="field" key={key}><span>{t(({ valid_from: 'validFrom', valid_until: 'validUntil', verified_on: 'verifiedOn', review_due: 'reviewDue' } as const)[key])}</span><input type="date" value={(key === 'valid_from' || key === 'valid_until' ? record[key] : approval[key]) ?? ''} onChange={event => key === 'valid_from' || key === 'valid_until' ? onChange(key, event.target.value || null) : onChange('approval', { ...approval, [key]: event.target.value || null })} /></label>)}
    </div>
  </EditorSection>
}

/** One certificate status: which standard, who holds it, what it covers, until when, and from which document. */
export function CertificationForm({ record, setRecord, language, snapshot, existing }: Props) {
  const certificate = record as CertificationRecord
  const t = (key: AdminMessage) => adminLabel(language, key)
  const change = (key: keyof CertificationRecord, value: unknown) => setRecord({ ...certificate, [key]: value })
  const schemes = snapshot.records.filter(item => item.kind === 'certificates')
  const holders = snapshot.records.filter(item => item.kind === 'entities' || item.kind === 'sites')
  return <>
    <EditorSection title={t('sectionWhat')}>
      <div className="maintenance-grid">
        <label className="field"><span>{t('scheme')}</span><select disabled={existing} value={certificate.scheme} onChange={event => change('scheme', event.target.value)}><option value="">—</option>{schemes.map(item => <option key={item.key} value={item.id}>{item.title}</option>)}</select></label>
        <label className="field"><span>{t('holder')}</span><select disabled={existing} value={`${certificate.holder.kind}.${certificate.holder.id}`} onChange={event => {
          const item = holders.find(holder => `${holder.kind === 'entities' ? 'entity' : 'site'}.${holder.id}` === event.target.value)
          if (item) change('holder', { kind: item.kind === 'entities' ? 'entity' : 'site', id: item.id })
        }}><option value=".">—</option>{holders.map(item => <option key={item.key} value={`${item.kind === 'entities' ? 'entity' : 'site'}.${item.id}`}>{item.title}</option>)}</select></label>
        <label className="field"><span>{t('held')}</span><select value={String(certificate.held)} onChange={event => change('held', event.target.value === 'true')}><option value="true">{t('heldYes')}</option><option value="false">{t('heldNo')}</option></select></label>
        <label className="field"><span>{t('issuer')}</span><input value={certificate.issuer ?? ''} onChange={event => change('issuer', event.target.value || null)} /></label>
        <label className="field"><span>{t('certificateNumber')}</span><input value={certificate.certificate_number ?? ''} onChange={event => change('certificate_number', event.target.value || null)} /></label>
      </div>
    </EditorSection>
    <EditorSection title={t('covers')} help={t('coversHelp')}>
      <div className="maintenance-grid">{(['products', 'sites', 'markets'] as const).map(dimension => <ChooseMany key={dimension} label={t(dimension as AdminMessage)}
        options={scopeOptions(snapshot, dimension)} value={certificate.scope[dimension] ?? []} emptyText={t('everywhere')} searchText={t('searchOptions')}
        onChange={value => change('scope', { ...certificate.scope, [dimension]: value })} />)}</div>
    </EditorSection>
    <EvidenceFields evidence={certificate.evidence} onChange={value => change('evidence', value)} snapshot={snapshot} language={language} />
    <ApprovalFields record={certificate} onChange={(key, value) => change(key, value)} language={language} withUpdateDate />
    <label className="field"><span>{t('notes')}</span><textarea value={certificate.notes ?? ''} onChange={event => change('notes', event.target.value || null)} /></label>
  </>
}
