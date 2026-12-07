import { useEffect, useRef } from 'react'
import { formatDayFirst } from '../format'
import type { Language } from '../i18n'
import { functionLabel, knowledgeLabel, topicLabel } from './labels'
import { assignmentsOf, assignmentState, attributeValues, attentionFlags, currentEmployeeFactKeys, factValueGroups, isEntry, primaryFlag, type ContactAssignment, type KnowledgeEntry, type KnowledgeRecord } from './model'
import { employeeLabel } from '../admin/employeeLabels'
import { localToday } from '../admin/model'

type BrowserProps = { language: Language; records: Map<string, KnowledgeRecord>; open: (key: string) => void; asOf?: string }
const personFields = new Map<string, Parameters<typeof employeeLabel>[1]>([
  ['person.name', 'name'], ['person.email', 'email'],
  ['person.phone', 'phone'], ['person.function', 'position'],
])

export function recordTitle(record: KnowledgeRecord, language: Language): string {
  const personField = personFields.get(String(record.raw.predicate ?? ''))
  if (record.kind === 'facts' && personField && (record.raw.subject as { kind?: string } | undefined)?.kind === 'person') return `${employeeLabel(language, 'title')}: ${employeeLabel(language, personField)}`
  if (record.kind === 'topics') return topicLabel(language, record.id, record.title)
  if (isEntry(record) && typeof record.raw.topic === 'string') return topicLabel(language, record.raw.topic, record.title)
  if (record.kind === 'unassigned_contact' && record.raw.reason === 'missing_contact_name') return functionLabel(language, record.title)
  return record.kind === 'system' && record.id === 'resolution_policy' ? knowledgeLabel(language, record.id) : record.title
}

export function Flag({ value, language }: { value: string; language: Language }) {
  return <span className={`kb-status ${attentionFlags.has(value) ? 'attention' : value === 'approved' ? 'approved' : 'neutral'}`}>{knowledgeLabel(language, value)}</span>
}

export function FunctionChips({ entry, language, asOf = localToday() }: { entry: KnowledgeEntry; language: Language; asOf?: string }) {
  const assignments = assignmentsOf(entry)
  return <div className="kb-function-chips">{[...new Set(assignments.map(item => item.role))].map(role => <span key={role}>{functionLabel(language, role)}{roleStateLabel(assignments, role, asOf, language)}</span>)}</div>
}

function roleStateLabel(assignments: ContactAssignment[], role: string, asOf: string, language: Language): string {
  const states = assignments.filter(item => item.role === role).map(item => assignmentState(item, asOf))
  if (states.includes('current')) return ''
  return ` · ${employeeLabel(language, states.includes('planned') ? 'plannedContact' : 'previousContact')}`
}

function StoredValue({ value, language }: { value: unknown; language: Language }) {
  const t = (key: string) => knowledgeLabel(language, key)
  if (value === null || value === undefined || value === '') return <span className="kb-muted">{t('empty')}</span>
  if (typeof value === 'boolean') return <span>{t(value ? 'yes' : 'no')}</span>
  if (Array.isArray(value)) return value.length ? <ul className="kb-value-list">{value.map((item, i) => <li key={i}><StoredValue value={item} language={language} /></li>)}</ul> : <span>—</span>
  if (typeof value === 'object') return <dl className="kb-properties">{Object.entries(value).map(([key, item]) => <div key={key}><dt>{t(key)}</dt><dd><StoredValue value={item} language={language} /></dd></div>)}</dl>
  return <span>{typeof value === 'string' ? /^\d{4}-\d{2}-\d{2}T/.test(value) ? new Date(value).toLocaleString(language === 'de' ? 'de-DE' : 'en-GB') : formatDayFirst(value) : String(value)}</span>
}

function scopeText(assignment: ContactAssignment, records: Map<string, KnowledgeRecord>, language: Language): string {
  if ('valid_from' in assignment) return knowledgeLabel(language, 'sharedDirectory')
  const names = Object.entries(assignment.scope).flatMap(([kind, ids]) => ids.map(id => records.get(`${kind === 'respondents' || kind === 'manufacturers' ? 'entities' : kind}.${id}`)?.title ?? id))
  return names.length ? names.join(' · ') : knowledgeLabel(language, 'generalContext')
}

function Attribute({ keys, attribute, language, records, open }: BrowserProps & { keys: string[]; attribute: string }) {
  const t = (key: string) => knowledgeLabel(language, key)
  const groups = attributeValues(keys, attribute, records, language)
  return <div className="kb-person-attribute"><dt>{t(attribute)}</dt><dd>{groups.length ? groups.map((group, index) =>
    <details className="kb-attribute-evidence" key={index}>
      <summary><span>{group.value ?? t('restricted')}</span><small>{t('sources')} ↗</small></summary>
      <div>{group.factKeys.map(key => {
        const fact = records.get(key)!
        return <button key={key} onClick={() => open(key)}><span>{fact.subtitle}</span><small>{(fact.related.sources ?? []).map(source => records.get(source)?.title).join(' · ')}</small></button>
      })}</div>
    </details>) : <span className="kb-muted">{t('empty')}</span>}</dd></div>
}

function EmployeeDetails({ entry, language, records, open, asOf = localToday() }: BrowserProps & { entry: KnowledgeEntry }) {
  const t = (key: string) => knowledgeLabel(language, key)
  const assignments = assignmentsOf(entry)
  const roles = [...new Set(assignments.map(item => item.role))]
  const currentFacts = currentEmployeeFactKeys(entry, asOf)
  const differences = ['phone', 'email', 'position'].some(field => attributeValues(currentFacts, field, records, language).length > 1)
  const organizations = [...new Set(assignments.map(item => records.get(`entities.${item.subject.id}`)?.title ?? item.subject.id))]
  return <>
    <p className="kb-person-organization">{organizations.join(' · ')}</p>
    <FunctionChips entry={entry} language={language} asOf={asOf} />
    <section className="kb-detail-section"><h3>{t('contactDetails')}</h3>
      {currentFacts.length ? <dl className="kb-person-info">{['position', 'phone', 'email'].filter(attribute => attributeValues(currentFacts, attribute, records, language).length).map(attribute => <Attribute key={attribute} keys={currentFacts} attribute={attribute} language={language} records={records} open={open} />)}</dl> : <p className="kb-small kb-muted">{t('noCurrentContact')}</p>}
    </section>
    {differences && <p className="kb-callout warning">{t('personDifferences')}</p>}
    <section className="kb-detail-section"><h3>{t('roleDetails')}</h3>
      <div className="kb-function-list">{roles.map(role => <details className="kb-function-card" key={role}>
        <summary><strong>{functionLabel(language, role)}{roleStateLabel(assignments, role, asOf, language)}</strong><span>{[...new Set(assignments.filter(item => item.role === role).map(item => scopeText(item, records, language)))].join(' · ')}</span></summary>
        {assignments.filter(item => item.role === role).map(assignment => <div className="kb-assignment" key={assignment.key}>
          <h4>{employeeLabel(language, `${assignmentState(assignment, asOf)}Contact`)}</h4>
          {'valid_from' in assignment && <p className="kb-small">{assignment.valid_from ? `${t('valid_from')}: ${formatDayFirst(assignment.valid_from)}` : employeeLabel(language, 'unknownStart')}{assignment.valid_until && ` · ${t('valid_until')}: ${formatDayFirst(assignment.valid_until)}`}{assignment.superseded && ` · ${employeeLabel(language, 'superseded')}`}</p>}
          <dl className="kb-person-info">{['position', 'phone', 'email', 'availability'].filter(attribute => attributeValues(assignment.fact_keys, attribute, records, language).length).map(attribute => <Attribute key={attribute} keys={assignment.fact_keys} attribute={attribute} language={language} records={records} open={open} />)}</dl>
        </div>)}
      </details>)}</div>
    </section>
    <p className="kb-small kb-muted">{assignments.some(item => 'valid_from' in item) ? employeeLabel(language, 'help') : t('personGrouping')}</p>
  </>
}

function FactDetails({ record, language, records, open }: BrowserProps & { record: KnowledgeRecord }) {
  const t = (key: string) => knowledgeLabel(language, key)
  const raw = record.raw
  const evidence = raw.evidence as { source_id: string; purpose: string; locator: string | null }[]
  const scope = Object.entries(raw.scope as Record<string, string[]>).filter(([, ids]) => ids.length)
  const meanings = (record.related.intents ?? []).map(key => records.get(key)).filter(
    (item): item is KnowledgeRecord => item?.kind === 'intents' && typeof item.raw.description === 'string' && Boolean(item.raw.description.trim()))
  const equivalent = record.flags.includes('retired') ? factValueGroups([...records.values()].filter(item => item.kind === 'facts'), language)
    .find(group => group.variants.some(item => item.key === record.key) && group.preferred.key !== record.key && !group.preferred.flags.includes('retired')) : undefined
  return <>
    {equivalent && <p className="kb-callout">{language === 'de' ? 'Dieser ältere Datensatz verwendet eine andere Schreibweise derselben Nummer. „Stillgelegt“ betrifft den Datensatz, nicht die Nummer.' : 'This earlier record uses another format of the same number. “Retired” refers to this record, not the number.'} <button className="text-button" onClick={() => open(equivalent.preferred.key)}>{language === 'de' ? 'Anderen Datensatz ansehen' : 'View the other record'} ↗</button></p>}
    <section className="kb-fact-value"><span>{t('value')}</span><p>{record.values?.[language] ?? t('restricted')}</p></section>
    {meanings.length > 0 && <section className="kb-detail-section"><h3>{t('answerMeaning')}</h3>
      {meanings.map(meaning => <div className="kb-evidence" key={meaning.key}>
        <button className="kb-source-title" onClick={() => open(meaning.key)}>{recordTitle(meaning, language)} ↗</button>
        <p className="kb-prose">{String(meaning.raw.description)}</p>
      </div>)}
    </section>}
    <section className="kb-detail-section"><h3>{t('scope')}</h3>
      <p className="kb-scope-caption">{(record.related.subject ?? []).map(key => records.get(key)?.title).join(' · ')}</p>
      {scope.length ? <dl className="kb-properties">{scope.map(([kind, ids]) => <div key={kind}><dt>{t(kind)}</dt><dd>{ids.map(id => records.get(`${['respondents', 'manufacturers'].includes(kind) ? 'entities' : kind}.${id}`)?.title ?? id).join(' · ')}</dd></div>)}</dl> : <p className="kb-small kb-muted">{t('noScope')}</p>}
    </section>
    <section className="kb-detail-section"><h3>{t('dates')}</h3><StoredValue language={language} value={{ ...(raw.approval as object), valid_from: raw.valid_from, valid_until: raw.valid_until }} /></section>
    <section className="kb-detail-section"><h3>{t('sources')}</h3>{evidence.map((item, index) => {
      const source = records.get(`sources.${item.source_id}`)
      return <div className="kb-evidence" key={index}><div className="kb-evidence-top"><span>{t(item.purpose)}</span>{source && primaryFlag(source) && <Flag value={primaryFlag(source)!} language={language} />}</div>
        <button className="kb-source-title" onClick={() => open(`sources.${item.source_id}`)}>{source?.title ?? item.source_id} ↗</button>
        {item.locator && <p>{item.locator}</p>}{source?.source_url && <a href={source.source_url} target="_blank" rel="noreferrer">{t('openSource')} ↗</a>}
      </div>
    })}</section>
    <CertificateFiles keys={record.related.certificate_files ?? []} language={language} records={records} open={open} />
    {typeof raw.notes === 'string' && <section className="kb-detail-section"><h3>{t('notes')}</h3><p className="kb-prose">{raw.notes}</p></section>}
  </>
}

function CertificateFiles({ keys, language, records, open }: BrowserProps & { keys: string[] }) {
  const sources = keys.map(key => records.get(key)).filter((record): record is KnowledgeRecord => Boolean(record?.source_url))
  if (!sources.length) return null
  return <section className="kb-detail-section">
    <h3>{knowledgeLabel(language, 'certificate_files')}</h3>
    <p className="kb-small kb-muted">{knowledgeLabel(language, 'certificateFilesHelp')}</p>
    {sources.map(source => <div className="kb-evidence" key={source.key}>
      <button className="kb-source-title" onClick={() => open(source.key)}>{source.title} ↗</button>
      {typeof source.raw.valid_until === 'string' && <p>{knowledgeLabel(language, 'valid_until')}: {formatDayFirst(source.raw.valid_until)}</p>}
      {primaryFlag(source) && <Flag value={primaryFlag(source)!} language={language} />}
      <a href={source.source_url!} target="_blank" rel="noreferrer">{knowledgeLabel(language, 'openSource')} ↗</a>
    </div>)}
  </section>
}

function FactTable({ keys, language, records, open }: BrowserProps & { keys: string[] }) {
  const groups = new Map<string, KnowledgeRecord[]>()
  for (const key of keys) {
    const fact = records.get(key)
    if (!fact) continue
    const predicate = String(fact.raw.predicate)
    groups.set(predicate, [...(groups.get(predicate) ?? []), fact])
  }
  return <dl className="kb-fact-table">{[...groups].map(([predicate, facts]) => <div key={predicate}>
    <dt>{recordTitle(facts[0], language)}</dt><dd>{factValueGroups(facts, language).map(({ preferred: fact, variants }) => <div key={fact.key}>
      <button className="kb-fact-cell" onClick={() => open(fact.key)}>
        <span>{fact.values?.[language] ?? knowledgeLabel(language, 'restricted')}</span><small>{fact.subtitle}</small>
        <small className="kb-cell-source">{knowledgeLabel(language, 'variantDetails')} ↗{primaryFlag(fact) && primaryFlag(fact) !== 'approved' && <Flag value={primaryFlag(fact)!} language={language} />}</small>
      </button>
      {variants.length > 1 && <details className="kb-number-variants"><summary>{language === 'de' ? 'Quellen & Schreibweisen' : 'Sources & number formats'} ({variants.length})</summary>
        <p>{language === 'de' ? 'Dieselbe Nummer in unterschiedlicher Schreibweise. Frühere Datensätze bleiben als Nachweis erhalten.' : 'The same number in different formats. Earlier records remain available as evidence.'}</p>
        {variants.map(variant => <button className="kb-fact-cell" key={variant.key} onClick={() => open(variant.key)}><span>{variant.values?.[language]}</span><small>{variant.flags.includes('retired') ? (language === 'de' ? 'Früherer Datensatz · dieselbe Nummer' : 'Earlier record · same number') : knowledgeLabel(language, 'variantDetails')} ↗</small></button>)}
      </details>}
    </div>)}</dd>
  </div>)}</dl>
}

function EntryDetails({ entry, language, records, open, asOf }: BrowserProps & { entry: KnowledgeEntry }) {
  const t = (key: string) => knowledgeLabel(language, key)
  if (entry.kind === 'employee') return <EmployeeDetails entry={entry} language={language} records={records} open={open} asOf={asOf} />
  const topics = new Map<string, string[]>()
  for (const key of entry.fact_keys) {
    const topic = records.get(key)?.topics[0] ?? 'other'
    topics.set(topic, [...(topics.get(topic) ?? []), key])
  }
  return <>
    {typeof entry.raw.reason === 'string' && <p className="kb-callout warning">{t(entry.raw.reason)}</p>}
    {!entry.fact_keys.length && <p className="kb-callout">{t('noFacts')}</p>}
    {[...topics].map(([topic, keys]) => <section className="kb-detail-section" key={topic}>
      <h3>{topics.size > 1 ? topicLabel(language, topic, records.get(`topics.${topic}`)?.title ?? topic) : t('recordedDetails')}</h3>
      <FactTable keys={keys} language={language} records={records} open={open} />
    </section>)}
    <CertificateFiles keys={[...new Set(entry.fact_keys.flatMap(key => records.get(key)?.related.certificate_files ?? []))]} language={language} records={records} open={open} />
  </>
}

function LinkedRecords({ record, language, records, open }: BrowserProps & { record: KnowledgeRecord }) {
  const links = Object.entries(record.related).filter(([, keys]) => keys.length)
  return <>{links.map(([kind, keys]) => <details className="kb-disclosure" key={kind}><summary>{knowledgeLabel(language, kind)} ({keys.length})</summary>
    {keys.map(key => <button className="kb-simple-link" key={key} onClick={() => open(key)}>{records.has(key) ? recordTitle(records.get(key)!, language) : key} ↗</button>)}
  </details>)}</>
}

/** Edit and delete for the opened entry, shown as icons in its top-right corner. */
export type DetailActions = { onEdit?: () => void; onDelete?: () => void; onAddFact?: () => void; editLabel: string; deleteLabel: string; addFactLabel?: string }

function TrashIcon() {
  return <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M3 6h18" /><path d="M8 6V4h8v2" /><path d="M19 6l-1 14H6L5 6" /><path d="M10 11v6M14 11v6" /></svg>
}

function PencilIcon() {
  return <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M12 20h9" /><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z" /></svg>
}

export default function KnowledgeDetails({ record, language, records, open, goBack, canGoBack, asOf, actions }: BrowserProps & { record?: KnowledgeRecord; goBack: () => void; canGoBack: boolean; actions?: DetailActions }) {
  const t = (key: string) => knowledgeLabel(language, key)
  const panel = useRef<HTMLDivElement>(null)
  useEffect(() => { panel.current?.scrollTo(0, 0) }, [record?.key])
  return <div className="kb-detail" ref={panel} aria-label={t('record')}>
    {!record ? <div className="kb-placeholder"><span aria-hidden="true">◇</span><h2>{t('select')}</h2><p>{t('selectHelp')}</p></div> : <>
      {(canGoBack || actions?.onEdit || actions?.onDelete || actions?.onAddFact) && <div className="kb-detail-toolbar">
        {canGoBack ? <button className="kb-back" onClick={goBack}>← {t('back')}</button> : <span />}
        <div className="kb-detail-actions">
          {actions?.onAddFact && <button type="button" className="secondary small kb-add-fact" onClick={actions.onAddFact}>+ {actions.addFactLabel}</button>}
          {actions?.onEdit && <button type="button" className="icon-button" onClick={actions.onEdit} aria-label={actions.editLabel} title={actions.editLabel}><PencilIcon /></button>}
          {actions?.onDelete && <button type="button" className="icon-button danger" onClick={actions.onDelete} aria-label={actions.deleteLabel} title={actions.deleteLabel}><TrashIcon /></button>}
        </div>
      </div>}
      <div className="kb-detail-heading">
        {record.kind === 'employee' && <div className="kb-avatar" aria-hidden="true">{record.title.split(' ').map(word => word[0]).slice(0, 2).join('')}</div>}
        <p className="eyebrow">{t(isEntry(record) ? record.section : record.kind)}</p><h2>{recordTitle(record, language)}</h2>
        {!isEntry(record) && record.subtitle && <p className="kb-subtitle">{record.subtitle}</p>}
        <div className="kb-flags">{record.flags.map(flag => <Flag key={flag} value={flag} language={language} />)}</div>
      </div>
      {record.flags.includes('restricted') && <p className="kb-callout">{t('restrictedHelp')}</p>}
      {isEntry(record) ? <EntryDetails entry={record} language={language} records={records} open={open} asOf={asOf} /> : record.kind === 'facts'
        ? <FactDetails record={record} language={language} records={records} open={open} /> : <>
          {record.kind === 'certificates' && <p className="kb-callout">{t('certificateHelp')}</p>}
          {record.kind === 'certificates' && <CertificateFiles keys={record.related.certificate_files ?? []} language={language} records={records} open={open} />}
          {record.kind === 'sources' && (record.source_url ? <a className="primary button-link kb-open-source" href={record.source_url} target="_blank" rel="noreferrer">{t('openSource')} ↗</a> : record.raw.employee_confirmation ? <section className="kb-detail-section"><h3>{employeeLabel(language, 'reason')}</h3><StoredValue value={record.raw.employee_confirmation} language={language} /></section> : <p className="kb-callout">{t(record.flags.includes('restricted') ? 'sourceRestricted' : 'sourceMissing')}</p>)}
          <StoredValue value={record.kind === 'sources' && record.raw.employee_confirmation ? Object.fromEntries(Object.entries(record.raw).filter(([key]) => key !== 'employee_confirmation')) : record.raw} language={language} />
          {!!record.related.facts?.length && <details className="kb-disclosure"><summary>{t(record.kind === 'sources' ? 'sourceFacts' : 'relatedFacts')} ({record.related.facts.length})</summary><FactTable keys={record.related.facts} language={language} records={records} open={open} /></details>}
        </>}
      <details className="kb-disclosure kb-raw"><summary>{t('technicalDetails')}</summary>
        <code>{record.key}</code><pre>{JSON.stringify(record.raw, null, 2)}</pre>
        <LinkedRecords record={record} language={language} records={records} open={open} />
      </details>
    </>}
  </div>
}
