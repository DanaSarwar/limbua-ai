import { formatDayFirst } from '../format'
import type { Language } from '../i18n'
import Icon from '../ui/Icon'
import { knowledgeLabel } from './labels'
import { needsAttention, primaryFlag, scopeNames, type KnowledgeRecord } from './model'
import { screenLabel, type ScreenLabel } from './screenLabels'

export type FactActions = {
  onEdit?: (fact: KnowledgeRecord) => void
  onDelete?: (fact: KnowledgeRecord) => void
  onOpenSource: (key: string) => void
  onOpenSubject?: (key: string) => void
  onOpenCertificate?: (key: string) => void
}

/** A status chip only for problems; approved facts stay quiet. */
export function StatusChip({ record, language, hide = [] }: { record: KnowledgeRecord; language: Language; hide?: string[] }) {
  const flag = primaryFlag(record, true)
  if (!flag || flag === 'approved' || flag === 'superseded' || flag === 'inactive' || hide.includes(flag)) return null
  const tone = ['expired', 'evidence_unavailable', 'review_overdue'].includes(flag) ? 'danger' : needsAttention(record) ? 'warning' : ''
  return <span className={`chip ${tone}`}>{knowledgeLabel(language, flag)}</span>
}

/** The answer text, or a calm note for a protected value such as bank data. */
export function FactValue({ fact, language }: { fact: KnowledgeRecord; language: Language }) {
  const value = fact.values?.[language]
  return value == null ? <span className="kv-protected"><Icon name="lock" size={14} />{screenLabel(language, 'protectedValue')}</span> : <>{value}</>
}

type Evidence = { source_id: string; locator: string | null; purpose?: string }

/** The documents behind a record, each with its location and a link to the file. */
export function SourceList({ evidence, records, language, onOpenSource }: {
  evidence: Evidence[]; records: Map<string, KnowledgeRecord>; language: Language; onOpenSource: (key: string) => void
}) {
  const t = (key: ScreenLabel) => screenLabel(language, key)
  return <ul>{evidence.map((item, index) => {
    const source = records.get(`sources.${item.source_id}`)
    return <li key={index}>
      <button type="button" className="link-button" onClick={() => onOpenSource(`sources.${item.source_id}`)}>{source?.title ?? item.source_id}</button>
      {item.locator && <span className="muted">{item.locator}</span>}
      {source && <StatusChip record={source} language={language} />}
      {source?.source_url && <a className="kv-file" href={source.source_url} target="_blank" rel="noreferrer">{t('openFile')}<Icon name="external" size={13} /></a>}
    </li>
  })}</ul>
}

/** One fact: a single row that opens in place to show where it comes from and what can be done. */
export default function FactRow({ fact, records, language, open, onToggle, actions, showSubject = false }: {
  fact: KnowledgeRecord; records: Map<string, KnowledgeRecord>; language: Language; open: boolean
  onToggle: () => void; actions: FactActions; showSubject?: boolean
}) {
  const t = (key: ScreenLabel) => screenLabel(language, key)
  const raw = fact.raw as { approval?: { owner?: string; verified_on?: string | null; review_due?: string | null }; valid_from?: string | null
    valid_until?: string | null; evidence?: Evidence[]; notes?: string | null }
  const only = scopeNames(fact, records)
  // Contract 2.0: a certificate status is derived from its certificate record and edited there.
  const certificate = fact.related.certification?.[0]
  const subjectKey = fact.related.subject?.[0]
  const questions = (fact.related.intents ?? []).flatMap(key => {
    const byLanguage = records.get(key)?.raw.questions as Record<string, string[]> | undefined
    return byLanguage?.[language] ?? byLanguage?.en ?? []
  }).slice(0, 3)
  const validity = [raw.valid_from && `${t('from')} ${formatDayFirst(raw.valid_from)}`, raw.valid_until && `${t('until')} ${formatDayFirst(raw.valid_until)}`].filter(Boolean).join(' ')
  return <li className={`kv-fact${open ? ' open' : ''}${needsAttention(fact) ? ' attention' : ''}`} id={`fact-${fact.id}`}>
    <button type="button" className="kv-fact-row" aria-expanded={open} onClick={onToggle}>
      <span className="kv-fact-label">{fact.title}
        {showSubject && subjectKey && <small>{records.get(subjectKey)?.title}</small>}
        {only.length > 0 && <small className="only">{t('onlyFor')} {only.join(', ')}</small>}
      </span>
      <span className="kv-fact-value"><FactValue fact={fact} language={language} /></span>
      <span><StatusChip record={fact} language={language} /></span>
      <Icon name="chevronRight" size={16} />
    </button>
    {open && <div className="kv-fact-detail">
      <dl className="kv-meta">
        {showSubject && subjectKey && <div><dt>{t('appliesTo')}</dt><dd>{actions.onOpenSubject
          ? <button type="button" className="link-button" onClick={() => actions.onOpenSubject!(subjectKey)}>{records.get(subjectKey)?.title}</button>
          : records.get(subjectKey)?.title}</dd></div>}
        {raw.approval?.verified_on && <div><dt>{t('checked')}</dt><dd>{formatDayFirst(raw.approval.verified_on)}</dd></div>}
        {raw.approval?.review_due && fact.raw.predicate?.toString().startsWith('certification.') && <div><dt>{t('nextReview')}</dt><dd>{formatDayFirst(raw.approval.review_due)}</dd></div>}
        {validity && <div><dt>{t('valid')}</dt><dd>{validity}</dd></div>}
        {raw.approval?.owner && <div><dt>{t('owner')}</dt><dd>{t(`owner_${raw.approval.owner}` as ScreenLabel)}</dd></div>}
      </dl>
      {!!raw.evidence?.length && <div className="kv-detail-block"><h4>{t('sourcesTitle')}</h4>
        <SourceList evidence={raw.evidence} records={records} language={language} onOpenSource={actions.onOpenSource} /></div>}
      {questions.length > 0 && <div className="kv-detail-block"><h4>{t('questions')}</h4><ul>{questions.map(question => <li key={question} className="kv-quote">“{question}”</li>)}</ul></div>}
      {raw.notes && <p className="kv-notes">{raw.notes}</p>}
      {certificate ? <div className="kv-fact-actions">
        <span className="muted">{t('fromCertificate')}</span>
        {actions.onOpenCertificate && <button type="button" className="secondary small" onClick={() => actions.onOpenCertificate!(certificate)}>{t('openCertificate')}</button>}
      </div> : (actions.onEdit || actions.onDelete) && <div className="kv-fact-actions">
        {actions.onEdit && <button type="button" className="secondary small" onClick={() => actions.onEdit!(fact)}><Icon name="edit" size={15} />{t('edit')}</button>}
        {actions.onDelete && <button type="button" className="text-button danger" onClick={() => actions.onDelete!(fact)}><Icon name="trash" size={15} />{t('delete')}</button>}
      </div>}
    </div>}
  </li>
}
