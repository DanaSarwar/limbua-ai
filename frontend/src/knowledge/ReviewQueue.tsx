import { useState } from 'react'
import { formatDayFirst } from '../format'
import type { Language } from '../i18n'
import Icon from '../ui/Icon'
import { FactValue, SourceList, StatusChip } from './FactRow'
import { reviewReason, type KnowledgeRecord } from './model'
import { screenLabel, type ScreenLabel } from './screenLabels'

const kindLabels: Record<string, ScreenLabel> = { facts: 'reviewFact', sources: 'reviewSource', contacts: 'reviewContact', certifications: 'reviewCertification' }

/** The reasons present in a list, with how many items each has, in the order of urgency. */
export function reasonCounts(items: KnowledgeRecord[]): [string, number][] {
  const counts = new Map<string, number>()
  for (const item of items) { const reason = reviewReason(item); if (reason) counts.set(reason, (counts.get(reason) ?? 0) + 1) }
  return [...counts.entries()]
}

/** To review as a work queue: out-of-date certificates and documents and unclear values, one in focus with the actions that fix it. */
export default function ReviewQueue({ items, records, language, working, notice, initialReason = '', onRetire, onEdit, onOpenSource, onOpenSubject, onOpenContact }: {
  items: KnowledgeRecord[]; records: Map<string, KnowledgeRecord>; language: Language; working: boolean; notice: string; initialReason?: string
  onRetire: (fact: KnowledgeRecord) => void; onEdit: (record: KnowledgeRecord) => void
  onOpenSource: (key: string) => void; onOpenSubject: (key: string, fact?: string) => void; onOpenContact: (record: KnowledgeRecord) => void
}) {
  const t = (key: ScreenLabel) => screenLabel(language, key)
  const [chosenReason, setReason] = useState(initialReason)
  const [index, setIndex] = useState(0)
  const reasons = reasonCounts(items)
  // When the last item of a reason is fixed, the filter falls back to all items.
  const reason = reasons.some(([key]) => key === chosenReason) ? chosenReason : ''
  const shown = reason ? items.filter(item => reviewReason(item) === reason) : items
  if (!items.length) return <div className="card kv-queue-empty"><Icon name="check" size={34} /><p>{t('queueEmpty')}</p>{notice && <p className="notice">{notice}</p>}</div>
  // A fixed item leaves the list; the same position then shows the next one.
  const position = Math.min(index, shown.length - 1)
  const item = shown[position]
  const why = reviewReason(item)
  const subjectKey = item.related.subject?.[0]
  const raw = item.raw as { valid_from?: string | null; valid_until?: string | null; approval?: { review_due?: string | null }; evidence?: { source_id: string; locator: string | null }[]; notes?: string }
  // Only the date that explains the reason: when it expired or when the update was due.
  const due = { reasonExpired: raw.valid_until, reasonExpiresSoon: raw.valid_until, reasonOverdue: raw.approval?.review_due,
    reasonReviewSoon: raw.approval?.review_due }[why ?? ''] ?? null
  const isValue = item.kind === 'facts' || item.kind === 'certifications'
  return <div className="kv-queue">
    <section className="card kv-queue-list" aria-label={t('upNext')}>
      {reasons.length > 1 && <div className="kv-queue-filters" role="group" aria-label={t('filterReason')}>
        <button type="button" className="chip" aria-pressed={!reason} onClick={() => { setReason(''); setIndex(0) }}>{t('allReasons')} {items.length}</button>
        {reasons.map(([key, count]) => <button type="button" key={key} className="chip" aria-pressed={reason === key} onClick={() => { setReason(key); setIndex(0) }}>{t(`short_${key}` as ScreenLabel)} {count}</button>)}
      </div>}
      <ol>{shown.map((record, number) => <li key={record.key}>
        <button type="button" className="kv-queue-item" aria-current={number === position || undefined} onClick={() => setIndex(number)}>
          <strong>{record.title}</strong>
          <small>{record.related.subject?.[0] ? records.get(record.related.subject[0])?.title : t(kindLabels[record.kind] ?? 'reviewFact')} · {t(`short_${reviewReason(record) ?? 'reasonExpired'}` as ScreenLabel)}</small>
        </button>
      </li>)}</ol>
    </section>
    <section className="card kv-focus" aria-live="polite">
      <div className="kv-focus-top"><span>{position + 1} {t('queueOf')} {shown.length} · {t(kindLabels[item.kind] ?? 'reviewFact')}</span><StatusChip record={item} language={language} /></div>
      <h2>{item.title}</h2>
      {subjectKey && <button type="button" className="link-button" onClick={() => onOpenSubject(subjectKey, item.key)}>{records.get(subjectKey)?.title}</button>}
      {/* A document's title already says what it is; only a value is worth its own box. */}
      {isValue && <div className="kv-focus-value"><FactValue fact={item} language={language} /></div>}
      {why && <p className="kv-why"><Icon name="alert" size={17} /><span>{t(why as ScreenLabel)}{due && ` (${formatDayFirst(due)})`}</span></p>}
      {/* A value on hold carries its own explanation: which sources disagree and what to decide. */}
      {why === 'reasonUnclear' && raw.notes && <div className="kv-detail-block"><h4>{t('whatIsUnclear')}</h4><p className="kv-unclear">{raw.notes}</p></div>}
      {!!raw.evidence?.length && <div className="kv-detail-block"><h4>{t('sourcesTitle')}</h4>
        <SourceList evidence={raw.evidence} records={records} language={language} onOpenSource={onOpenSource} /></div>}
      {notice && <p className="notice" role="status" style={{ marginTop: 16 }}>{notice}</p>}
      <div className="kv-focus-actions">
        {isValue && <>
          <button type="button" className="primary" disabled={working} onClick={() => onEdit(item)}><Icon name="edit" size={16} />{t(item.kind === 'certifications' ? 'enterNewCertificate' : 'changeValue')}</button>
          <button type="button" className="secondary" disabled={working} onClick={() => onRetire(item)}><Icon name="retire" size={16} />{t('retire')}</button>
        </>}
        {item.kind === 'sources' && <>
          <button type="button" className="primary" disabled={working} onClick={() => onEdit(item)}><Icon name="edit" size={16} />{t('editDocument')}</button>
          <button type="button" className="secondary" onClick={() => onOpenSource(item.key)}>{t('openDocument')}</button>
        </>}
        {item.kind === 'contacts' && <button type="button" className="primary" onClick={() => onOpenContact(item)}>{t('openPerson')}</button>}
        <span className="spacer" />
        <button type="button" className="text-button" disabled={shown.length < 2} onClick={() => setIndex((position + 1) % shown.length)}>{t('skip')}<Icon name="arrowRight" size={15} /></button>
      </div>
    </section>
  </div>
}
