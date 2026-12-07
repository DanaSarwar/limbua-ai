import { useState, type CSSProperties } from 'react'
import { formatDayFirst } from '../format'
import type { Language } from '../i18n'
import Icon from '../ui/Icon'
import { knowledgeLabel } from './labels'
import { FunctionChips } from './KnowledgeDetails'
import FactRow, { SourceList, StatusChip, type FactActions } from './FactRow'
import { Crumbs } from './SubjectProfile'
import { attributeValues, currentEmployeeFactKeys, needsAttention, type KnowledgeEntry, type KnowledgeRecord, type SubjectKind } from './model'
import { screenLabel, type ScreenLabel } from './screenLabels'

const columns = (value: string) => ({ '--columns': value }) as CSSProperties

/** A search field for a list page. */
function ListSearch({ value, onChange, language }: { value: string; onChange: (value: string) => void; language: Language }) {
  const label = screenLabel(language, 'searchList')
  return <label className="search-field"><Icon name="search" size={16} /><span className="sr-only">{label}</span>
    <input type="search" value={value} placeholder={label} onChange={event => onChange(event.target.value)} /></label>
}
const matchesAll = (text: string, query: string) => query.toLocaleLowerCase().trim().split(/\s+/).filter(Boolean).every(word => text.toLocaleLowerCase().includes(word))

/** Companies, sites or products as one readable table; products nest under their family. */
export function SubjectIndex({ kind, records, factsBySubject, reviewCounts = new Map(), language, onOpen }: {
  kind: SubjectKind; records: Map<string, KnowledgeRecord>; factsBySubject: Map<string, KnowledgeRecord[]>; reviewCounts?: Map<string, number>
  language: Language; onOpen: (key: string) => void
}) {
  const t = (key: ScreenLabel) => screenLabel(language, key)
  const [query, setQuery] = useState('')
  const items = [...records.values()].filter(record => record.kind === kind && !(record.raw as { external?: boolean }).external)
  const parentOf = (record: KnowledgeRecord) => (record.raw as { parent_id?: string | null }).parent_id
  // Families first, each followed by its variants.
  const ordered = kind === 'products'
    ? items.filter(item => !parentOf(item)).sort((a, b) => a.title.localeCompare(b.title))
      .flatMap(parent => [parent, ...items.filter(item => parentOf(item) === parent.id).sort((a, b) => a.title.localeCompare(b.title))])
    : items.sort((a, b) => a.title.localeCompare(b.title))
  const all = [...ordered, ...items.filter(item => !ordered.includes(item))]
  const visible = all.filter(record => matchesAll(`${record.title} ${record.subtitle}`, query))
  return <>
    {items.length > 6 && <div className="toolbar"><ListSearch value={query} onChange={setQuery} language={language} /></div>}
    <div className="data-table" role="table" aria-label={t(kind)} style={columns('minmax(0, 1fr) 90px 110px')}>
      <div className="data-head" role="row"><span role="columnheader">{t('name')}</span><span role="columnheader">{t('facts')}</span><span role="columnheader">{t('toReview')}</span></div>
      {visible.map(record => {
        const facts = factsBySubject.get(record.key) ?? []
        const attention = reviewCounts.get(record.key) ?? 0
        return <button type="button" role="row" key={record.key} className={`data-row${parentOf(record) && !query ? ' nested' : ''}`} onClick={() => onOpen(record.key)}>
          <span role="cell" className="cell-name"><strong>{record.title}</strong>{record.subtitle && <small title={record.subtitle}>{record.subtitle}</small>}</span>
          <span role="cell" className="cell-num">{facts.length || '—'}</span>
          <span role="cell">{attention > 0 ? <span className="chip warning">{attention}</span> : <span className="muted">—</span>}</span>
        </button>
      })}
      {!visible.length && <p className="empty-state">{t('noMatches')}</p>}
    </div>
  </>
}

/** Everyone with a responsibility: name, functions and how to reach them. */
export function PeopleIndex({ people, records, language, asOf, onOpen }: {
  people: KnowledgeEntry[]; records: Map<string, KnowledgeRecord>; language: Language; asOf: string; onOpen: (key: string) => void
}) {
  const t = (key: ScreenLabel) => screenLabel(language, key)
  const [query, setQuery] = useState('')
  const first = (person: KnowledgeEntry, field: string) => attributeValues(currentEmployeeFactKeys(person, asOf), field, records, language)[0]?.value ?? ''
  const visible = [...people].sort((a, b) => a.title.localeCompare(b.title))
    .filter(person => matchesAll(`${person.title} ${first(person, 'email')} ${first(person, 'phone')}`, query))
  return <>
    {people.length > 6 && <div className="toolbar"><ListSearch value={query} onChange={setQuery} language={language} /></div>}
    <div className="data-table" role="table" aria-label={t('people')} style={columns('minmax(0, .9fr) minmax(0, 1.3fr) minmax(0, 1fr) minmax(0, .8fr)')}>
      <div className="data-head" role="row"><span role="columnheader">{t('name')}</span><span role="columnheader">{t('functions')}</span><span role="columnheader">{t('email')}</span><span role="columnheader">{t('phone')}</span></div>
      {visible.map(person => <button type="button" role="row" key={person.key} className="data-row" onClick={() => onOpen(person.key)}>
        <span role="cell" className="cell-name"><strong>{person.title}</strong></span>
        <span role="cell"><FunctionChips entry={person} language={language} asOf={asOf} /></span>
        <span role="cell" className="ellipsis">{first(person, 'email') || '—'}</span>
        <span role="cell" className="ellipsis">{first(person, 'phone') || '—'}</span>
      </button>)}
      {!visible.length && <p className="empty-state">{t('noMatches')}</p>}
    </div>
  </>
}

/** Validity in plain words: expired, days left, or a date. */
export function Validity({ source, asOf, language }: { source: KnowledgeRecord; asOf: string; language: Language }) {
  const t = (key: ScreenLabel) => screenLabel(language, key)
  const until = source.raw.valid_until as string | null | undefined
  if (!until) return <span className="muted">{t('noDate')}</span>
  // Works for documents and certificates alike: whole days between the check date and the end date.
  const left = Math.round((Date.parse(until) - Date.parse(asOf)) / (24 * 60 * 60 * 1000))
  if (left < 0) return <span className="chip danger">{t('expired')} · {formatDayFirst(until)}</span>
  return left <= 90 ? <span className="chip warning">{left} {t('expiresIn')}</span> : <span>{formatDayFirst(until)}</span>
}

/** All supporting documents, with search, type and an "expired or due" filter. */
export function DocumentIndex({ records, language, asOf, onOpen }: {
  records: Map<string, KnowledgeRecord>; language: Language; asOf: string; onOpen: (key: string) => void
}) {
  const t = (key: ScreenLabel) => screenLabel(language, key)
  const [query, setQuery] = useState('')
  const [type, setType] = useState('')
  const [problems, setProblems] = useState(false)
  const sources = [...records.values()].filter(record => record.kind === 'sources')
  const types = [...new Set(sources.map(source => String(source.raw.kind)))].sort()
  const visible = sources.filter(source => (!type || source.raw.kind === type) && (!problems || needsAttention(source))
    && matchesAll(`${source.title} ${source.raw.issuer ?? ''}`, query))
    .sort((a, b) => a.title.localeCompare(b.title))
  return <>
    <div className="toolbar">
      <ListSearch value={query} onChange={setQuery} language={language} />
      <select value={type} onChange={event => setType(event.target.value)} aria-label={t('type')}><option value="">{t('allTypes')}</option>{types.map(item => <option key={item} value={item}>{knowledgeLabel(language, item)}</option>)}</select>
      <label className="check"><input type="checkbox" checked={problems} onChange={event => setProblems(event.target.checked)} />{t('onlyProblems')}</label>
    </div>
    <div className="data-table" role="table" aria-label={t('sources')} style={columns('minmax(0, 1fr) 170px 150px 90px')}>
      <div className="data-head" role="row"><span role="columnheader">{t('name')}</span><span role="columnheader">{t('type')}</span><span role="columnheader">{t('validUntil')}</span><span role="columnheader">{t('usedBy')}</span></div>
      {visible.map(source => <button type="button" role="row" key={source.key} className="data-row" onClick={() => onOpen(source.key)}>
        <span role="cell" className="cell-name"><strong>{source.title}</strong>{typeof source.raw.issuer === 'string' && <small>{source.raw.issuer}</small>}</span>
        <span role="cell" className="muted ellipsis">{knowledgeLabel(language, String(source.raw.kind))}</span>
        <span role="cell"><Validity source={source} asOf={asOf} language={language} /></span>
        <span role="cell" className="cell-num">{source.related.facts?.length ?? 0} {t(source.related.facts?.length === 1 ? 'fact' : 'facts')}</span>
      </button>)}
      {!visible.length && <p className="empty-state">{t('noMatches')}</p>}
    </div>
  </>
}

/** One document: what it is, its file, and every fact that relies on it. */
export function DocumentPage({ source, records, language, asOf, actions, onEdit, onBack }: {
  source: KnowledgeRecord; records: Map<string, KnowledgeRecord>; language: Language; asOf: string
  actions: FactActions; onEdit?: () => void; onBack: () => void
}) {
  const t = (key: ScreenLabel) => screenLabel(language, key)
  const [opened, setOpened] = useState<Set<string>>(new Set())
  const raw = source.raw as { kind?: string; issuer?: string | null; issued_on?: string | null; valid_until?: string | null; notes?: string | null }
  const facts = (source.related.facts ?? []).map(key => records.get(key)).filter((fact): fact is KnowledgeRecord => Boolean(fact))
    .sort((a, b) => (records.get(a.related.subject?.[0] ?? '')?.title ?? '').localeCompare(records.get(b.related.subject?.[0] ?? '')?.title ?? '') || a.title.localeCompare(b.title))
  const toggle = (key: string) => setOpened(current => { const next = new Set(current); if (next.has(key)) next.delete(key); else next.add(key); return next })
  return <article className="page">
    <header className="kv-profile-head">
      <Crumbs parent={t('sources')} current={source.title} onBack={onBack} />
      <div className="kv-title-row">
        <div><h1>{source.title}</h1><p className="kv-kind">{knowledgeLabel(language, String(raw.kind))}<StatusChip record={source} language={language} /></p></div>
        <div className="actions">
          {onEdit && <button type="button" className="secondary small" onClick={onEdit}><Icon name="edit" size={15} />{t('editDocument')}</button>}
          {source.source_url && <a className="primary small" href={source.source_url} target="_blank" rel="noreferrer">{t('openFile')}<Icon name="external" size={15} /></a>}
        </div>
      </div>
      <dl className="kv-keyfacts">
        {raw.issuer && <div><dt>{t('issuer')}</dt><dd>{raw.issuer}</dd></div>}
        {raw.issued_on && <div><dt>{t('issued')}</dt><dd>{formatDayFirst(raw.issued_on)}</dd></div>}
        <div><dt>{t('validUntil')}</dt><dd><Validity source={source} asOf={asOf} language={language} /></dd></div>
      </dl>
      {raw.notes && <p className="kv-notes">{raw.notes}</p>}
    </header>
    <section className="card kv-section">
      <header className="card-head"><h2>{t('supports')} <span className="count">{facts.length}</span></h2></header>
      {facts.length ? <ul className="kv-facts">{facts.map(fact => <FactRow key={fact.key} fact={fact} records={records} language={language} showSubject
        open={opened.has(fact.key)} onToggle={() => toggle(fact.key)} actions={actions} />)}</ul> : <p className="empty-state">{t('noFactsYet')}</p>}
    </section>
  </article>
}

type CertificationRaw = { scheme: string; holder: { kind: string; id: string }; held: boolean; scope: Record<string, string[]>
  issuer: string | null; certificate_number: string | null; valid_from: string | null; valid_until: string | null
  evidence: { source_id: string; locator: string | null; purpose: string }[]; approval: { verified_on: string | null; review_due: string | null }; notes: string | null }

// The validity column already says expired or how many days are left.
const validityFlags = ['expired', 'expires_soon']
const holderKey = (holder: { kind: string; id: string }) => `${holder.kind === 'entity' ? 'entities' : 'sites'}.${holder.id}`

/** Every certificate status, grouped by standard: who holds it, what it covers, until when. */
export function CertificationIndex({ records, language, asOf, onOpen }: {
  records: Map<string, KnowledgeRecord>; language: Language; asOf: string; onOpen: (key: string) => void
}) {
  const t = (key: ScreenLabel) => screenLabel(language, key)
  const [query, setQuery] = useState('')
  const [current, setCurrent] = useState(true)
  const items = [...records.values()].filter(record => record.kind === 'certifications'
    && (!current || !record.flags.some(flag => ['expired', 'retired'].includes(flag)))
    && matchesAll(`${record.title} ${record.subtitle}`, query))
  const schemes = [...new Set(items.map(item => (item.raw as CertificationRaw).scheme))]
    .sort((a, b) => (records.get(`certificates.${a}`)?.title ?? a).localeCompare(records.get(`certificates.${b}`)?.title ?? b))
  return <>
    <div className="toolbar">
      <ListSearch value={query} onChange={setQuery} language={language} />
      <label className="check"><input type="checkbox" checked={current} onChange={event => setCurrent(event.target.checked)} />{t('currentOnly')}</label>
    </div>
    <div className="data-table" role="table" aria-label={t('certifications')} style={columns('minmax(0, .9fr) minmax(0, 1.2fr) 150px 200px')}>
      <div className="data-head" role="row"><span role="columnheader">{t('holder')}</span><span role="columnheader">{t('covers')}</span><span role="columnheader">{t('validUntil')}</span><span role="columnheader">{t('status')}</span></div>
      {schemes.map(scheme => <div key={scheme} role="rowgroup">
        <div className="data-group" role="row"><span role="cell">{records.get(`certificates.${scheme}`)?.title ?? scheme}</span></div>
        {items.filter(item => (item.raw as CertificationRaw).scheme === scheme).sort((a, b) => a.title.localeCompare(b.title)).map(item => {
          const raw = item.raw as CertificationRaw
          return <button type="button" role="row" key={item.key} className="data-row" onClick={() => onOpen(item.key)}>
            <span role="cell" className="cell-name"><strong>{records.get(holderKey(raw.holder))?.title ?? raw.holder.id}</strong></span>
            <span role="cell" className="ellipsis muted" title={item.subtitle}>{item.subtitle || t('coversAll')}</span>
            <span role="cell"><Validity source={item} asOf={asOf} language={language} /></span>
            <span role="cell" style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}><span className={`chip ${raw.held ? 'ok' : ''}`}>{t(raw.held ? 'held' : 'notHeld')}</span><StatusChip record={item} language={language} hide={validityFlags} /></span>
          </button>
        })}
      </div>)}
      {!items.length && <p className="empty-state">{t('noMatches')}</p>}
    </div>
  </>
}

/** One certificate: holder, coverage, issuer, dates and its documents. */
export function CertificationPage({ certification, records, language, asOf, actions, onEdit, onDelete, onBack }: {
  certification: KnowledgeRecord; records: Map<string, KnowledgeRecord>; language: Language; asOf: string
  actions: FactActions; onEdit?: () => void; onDelete?: () => void; onBack: () => void
}) {
  const t = (key: ScreenLabel) => screenLabel(language, key)
  const raw = certification.raw as CertificationRaw
  const holder = holderKey(raw.holder)
  return <article className="page">
    <header className="kv-profile-head">
      <Crumbs parent={t('certifications')} current={certification.title} onBack={onBack} />
      <div className="kv-title-row">
        <div><h1>{certification.title}</h1><p className="kv-kind"><span className={`chip ${raw.held ? 'ok' : ''}`}>{t(raw.held ? 'held' : 'notHeld')}</span><StatusChip record={certification} language={language} /></p></div>
        <div className="actions">
          {onDelete && <button type="button" className="text-button danger" onClick={onDelete}><Icon name="trash" size={15} />{t('delete')}</button>}
          {onEdit && <button type="button" className="secondary small" onClick={onEdit}><Icon name="edit" size={15} />{t('editCertificate')}</button>}
        </div>
      </div>
      <dl className="kv-keyfacts">
        <div><dt>{t('holder')}</dt><dd><button type="button" className="link-button" onClick={() => actions.onOpenSubject?.(holder)}>{records.get(holder)?.title ?? raw.holder.id}</button></dd></div>
        <div><dt>{t('covers')}</dt><dd>{certification.subtitle || t('coversAll')}</dd></div>
        {raw.issuer && <div><dt>{t('issuer')}</dt><dd>{raw.issuer}</dd></div>}
        {raw.certificate_number && <div><dt>{t('certificateNumber')}</dt><dd>{raw.certificate_number}</dd></div>}
        {raw.valid_from && <div><dt>{t('validFrom')}</dt><dd>{formatDayFirst(raw.valid_from)}</dd></div>}
        <div><dt>{t('validUntil')}</dt><dd><Validity source={certification} asOf={asOf} language={language} /></dd></div>
        {raw.approval.verified_on && <div><dt>{t('checked')}</dt><dd>{formatDayFirst(raw.approval.verified_on)}</dd></div>}
        {raw.approval.review_due && <div><dt>{t('nextReview')}</dt><dd>{formatDayFirst(raw.approval.review_due)}</dd></div>}
      </dl>
      {raw.notes && <p className="kv-notes">{raw.notes}</p>}
    </header>
    <section className="card kv-section">
      <header className="card-head"><h2>{t('sourcesTitle')} <span className="count">{raw.evidence.length}</span></h2></header>
      <div style={{ padding: '6px 18px 14px' }} className="kv-detail-block">
        <SourceList evidence={raw.evidence} records={records} language={language} onOpenSource={actions.onOpenSource} />
      </div>
    </section>
  </article>
}
