import { useEffect, useState } from 'react'
import { getKnowledgeHistory } from '../api'
import { formatDayFirst } from '../format'
import type { Language } from '../i18n'
import type { HistoryEvent } from '../admin/model'
import Icon, { type IconName } from '../ui/Icon'
import { FactValue, StatusChip } from './FactRow'
import { reasonCounts } from './ReviewQueue'
import { searchKnowledge, validityItems, type KnowledgeRecord, type KnowledgeSnapshot } from './model'
import { screenLabel, type ScreenLabel } from './screenLabels'

export type HomeTile = { view: 'entities' | 'sites' | 'products' | 'certifications' | 'people' | 'sources'; count: number; attention: number }
const tileIcons: Record<HomeTile['view'], IconName> = { entities: 'company', sites: 'site', products: 'product', certifications: 'certificate', people: 'people', sources: 'document' }
const kindIcons: Record<string, IconName> = { entities: 'company', sites: 'site', products: 'product', sources: 'document', certifications: 'certificate' }

/** The overview answers three questions: where is something, what needs a person, and what changes next. */
export default function KnowledgeHome({ snapshot, records, language, reviewItems, tiles, onSearchOpen, onReview, onTile, onOpenSource, onOpenHistory }: {
  snapshot: KnowledgeSnapshot; records: Map<string, KnowledgeRecord>; language: Language; reviewItems: KnowledgeRecord[]; tiles: HomeTile[]
  onSearchOpen: (record: KnowledgeRecord) => void; onReview: (reason?: string) => void; onTile: (view: HomeTile['view']) => void
  onOpenSource: (key: string) => void; onOpenHistory?: () => void
}) {
  const t = (key: ScreenLabel) => screenLabel(language, key)
  const [query, setQuery] = useState('')
  const [recent, setRecent] = useState<HistoryEvent[] | null>(null)
  useEffect(() => {
    let active = true
    // History is optional here: if it cannot load, the panel simply stays away.
    getKnowledgeHistory().then(data => { if (active) setRecent(data.events.slice(0, 5)) }).catch(() => { if (active) setRecent(null) })
    return () => { active = false }
  }, [snapshot.revision])
  const results = searchKnowledge(query, records)
  const validity = validityItems(snapshot.records, snapshot.as_of)
  const reasons = reasonCounts(reviewItems)
  return <div className="page">
    <header className="page-head"><h1>{t('knowledge')}</h1></header>
    <div className="kv-search">
      <label className="search-field large"><Icon name="search" /><span className="sr-only">{t('searchAll')}</span>
        <input type="search" value={query} placeholder={t('searchAll')} onChange={event => setQuery(event.target.value)} autoComplete="off"
          onKeyDown={event => { if (event.key === 'Escape') setQuery('') }} /></label>
      {query.trim() && <div className="kv-results" role="list">
        {!results.subjects.length && !results.facts.length && <p className="empty-state">{t('noMatches')}</p>}
        {results.subjects.length > 0 && <h3>{t('places')}</h3>}
        {results.subjects.map(record => <button type="button" role="listitem" key={record.key} className="kv-result subject" onClick={() => onSearchOpen(record)}>
          <Icon name={kindIcons[record.kind] ?? 'document'} size={16} /><span><strong>{record.title}</strong>{record.subtitle && <small className="ellipsis">{record.subtitle}</small>}</span>
        </button>)}
        {results.facts.length > 0 && <h3>{t('answers')}</h3>}
        {results.facts.map(fact => <button type="button" role="listitem" key={fact.key} className="kv-result" onClick={() => onSearchOpen(fact)}>
          <span><strong>{fact.title}</strong><small>{records.get(fact.related.subject?.[0] ?? '')?.title}</small></span>
          <span className="kv-result-value"><FactValue fact={fact} language={language} /></span>
          <StatusChip record={fact} language={language} />
        </button>)}
      </div>}
    </div>
    {reviewItems.length > 0 ? <section className="kv-attention" aria-labelledby="kv-attention-title">
      <span className="kv-attention-count">{reviewItems.length}</span>
      <div className="kv-attention-text">
        <strong id="kv-attention-title">{t('needsPerson')}</strong>
        <span>{t('needsPersonHelp')}</span>
        <div className="kv-reasons">{reasons.map(([reason, count]) => <button type="button" key={reason} className="chip" onClick={() => onReview(reason)}>{t(`short_${reason}` as ScreenLabel)} · {count}</button>)}</div>
      </div>
      <button type="button" className="primary" onClick={() => onReview()}>{t('startChecking')}<Icon name="arrowRight" size={16} /></button>
    </section> : <p className="kv-all-clear"><Icon name="check" />{t('queueEmpty')}</p>}
    <h2 className="kv-section-title">{t('browse')}</h2>
    <div className="kv-tiles">{tiles.map(tile => <button type="button" key={tile.view} className="kv-tile" onClick={() => onTile(tile.view)}>
      <span className="kv-tile-icon"><Icon name={tileIcons[tile.view]} /></span>
      <span className="kv-tile-text"><strong>{t(tile.view)}</strong>
        {tile.attention > 0 ? <small className="alert">{tile.attention} {t('toReview')}</small> : <small>{t('allCurrent')}</small>}</span>
      <span className="kv-tile-count">{tile.count}</span>
    </button>)}</div>
    <div className="kv-panels">
      <section className="card kv-panel" aria-labelledby="kv-validity-title">
        <header className="card-head"><h2 id="kv-validity-title">{t('expiringNext')}</h2><button type="button" className="text-button" onClick={() => onTile('sources')}>{t('allDocuments')}<Icon name="arrowRight" size={14} /></button></header>
        {validity.expired.length > 0 && <button type="button" className="kv-panel-row" onClick={() => onReview('reasonExpired')}>
          <span className="chip danger">{validity.expired.length} {t('expiredDocuments')}</span><Icon name="chevronRight" size={16} /></button>}
        {validity.upcoming.length ? <ul>{validity.upcoming.map(({ record, validUntil, daysLeft }) => <li key={record.key}>
          <button type="button" className="kv-panel-row" onClick={() => onOpenSource(record.key)}>
            <span className="ellipsis">{record.title}</span>
            {daysLeft <= 90 ? <span className="chip warning">{daysLeft} {t('expiresIn')}</span> : <span className="muted">{formatDayFirst(validUntil)}</span>}
          </button>
        </li>)}</ul> : <p className="kv-panel-empty">{t('nothingExpires')}</p>}
      </section>
      {recent && recent.length > 0 && <section className="card kv-panel" aria-labelledby="kv-recent-title">
        <header className="card-head"><h2 id="kv-recent-title">{t('recentChanges')}</h2>{onOpenHistory && <button type="button" className="text-button" onClick={onOpenHistory}>{t('allChanges')}<Icon name="arrowRight" size={14} /></button>}</header>
        <ul>{recent.map(event => <li key={event.id} className="kv-panel-row">
          <span><span className="ellipsis" style={{ display: 'block' }}>{event.reason ?? '—'}</span><small>{event.actor_name} · {formatDayFirst(event.timestamp.slice(0, 10))}</small></span>
        </li>)}</ul>
      </section>}
    </div>
    <p className="kv-foot">{t('updated')} {formatDayFirst(snapshot.updated_on)}</p>
  </div>
}
