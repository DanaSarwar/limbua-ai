import { useEffect, useState } from 'react'
import type { Language } from '../i18n'
import Icon from '../ui/Icon'
import { topicLabel } from './labels'
import FactRow, { FactValue, type FactActions } from './FactRow'
import { assignmentsOf, isContactFact, needsAttention, profileSections, type KnowledgeEntry, type KnowledgeRecord } from './model'
import { screenLabel, type ScreenLabel } from './screenLabels'

const kindNames: Record<string, ScreenLabel> = { entities: 'entity', sites: 'site', products: 'product' }
// Key details shown in the header, found by the end of their predicate.
const keyDetails: [ScreenLabel, RegExp][] = [['address', /address\.full$/], ['phone', /(^|\.)phone$/], ['email', /email\.general$/], ['website', /website$/]]

/** Two letters for a person's badge ("Alex Example" → "AE"). */
export function initials(name: string): string {
  return name.split(/\s+/).filter(Boolean).slice(0, 2).map(part => part[0]?.toUpperCase() ?? '').join('')
}

/** Back to the list, as a short path: "Companies / Wolkenbohne GmbH". */
export function Crumbs({ parent, current, onBack }: { parent: string; current: string; onBack: () => void }) {
  return <nav className="crumbs" aria-label="Breadcrumb"><button type="button" onClick={onBack}>{parent}</button><Icon name="chevronRight" size={14} /><span className="ellipsis">{current}</span></nav>
}

/** One company, site or product: its key details on top, then every fact by section. */
export default function SubjectProfile({ subject, facts, records, people, language, focusFact, actions, onAddFact, onOpenPerson, onBack }: {
  subject: KnowledgeRecord; facts: KnowledgeRecord[]; records: Map<string, KnowledgeRecord>; people: KnowledgeEntry[]
  language: Language; focusFact?: string; actions: FactActions
  onAddFact?: () => void; onOpenPerson: (key: string) => void; onBack: () => void
}) {
  const t = (key: ScreenLabel) => screenLabel(language, key)
  const [query, setQuery] = useState('')
  const [onlyReview, setOnlyReview] = useState(false)
  const [opened, setOpened] = useState<Set<string>>(() => new Set(focusFact ? [focusFact] : []))
  useEffect(() => {
    if (!focusFact) return
    setOpened(current => new Set([...current, focusFact]))
    // Let the row render open, then bring it into view.
    window.setTimeout(() => document.getElementById(`fact-${records.get(focusFact)?.id}`)?.scrollIntoView({ block: 'center' }), 50)
  }, [focusFact, records])
  const words = query.toLocaleLowerCase().trim().split(/\s+/).filter(Boolean)
  const visible = facts.filter(fact => (!onlyReview || needsAttention(fact))
    && words.every(word => `${fact.title} ${Object.values(fact.values ?? {}).join(' ')}`.toLocaleLowerCase().includes(word)))
  const grouped = profileSections(visible, records)
  const attention = facts.filter(needsAttention).length
  // Facts of other subjects limited to this one, for example a certificate that covers this product.
  const ownKeys = new Set(facts.map(fact => fact.key))
  const also = (subject.related.facts ?? []).map(key => records.get(key))
    .filter((fact): fact is KnowledgeRecord => Boolean(fact && !ownKeys.has(fact.key) && !fact.flags.includes('retired') && !isContactFact(fact)))
  const details = keyDetails.flatMap(([label, pattern]) => {
    const fact = facts.find(item => pattern.test(String(item.raw.predicate)) && !Object.values((item.raw.scope ?? {}) as Record<string, string[]>).some(ids => ids.length))
    return fact ? [[label, fact] as const] : []
  })
  const raw = subject.raw as { operated_by?: string; default_manufacturer?: string; default_site?: string; parent_id?: string }
  const links = ([['operatedBy', raw.operated_by && `entities.${raw.operated_by}`], ['maker', raw.default_manufacturer && `entities.${raw.default_manufacturer}`],
    ['madeAt', raw.default_site && `sites.${raw.default_site}`], ['parent', raw.parent_id && `products.${raw.parent_id}`]] as [ScreenLabel, string | undefined][])
    .filter((item): item is [ScreenLabel, string] => Boolean(item[1]) && records.has(item[1] as string))
  const contacts = people.filter(person => assignmentsOf(person).some(item => `${item.subject.kind === 'entity' ? 'entities' : item.subject.kind}.${item.subject.id}` === subject.key))
  const toggle = (key: string) => setOpened(current => { const next = new Set(current); if (next.has(key)) next.delete(key); else next.add(key); return next })
  const showAlso = also.length > 0 && !onlyReview && !words.length
  return <article className="page">
    <header className="kv-profile-head">
      <Crumbs parent={t(subject.kind as ScreenLabel)} current={subject.title} onBack={onBack} />
      <div className="kv-title-row">
        <div><h1>{subject.title}</h1><p className="kv-kind">{t(kindNames[subject.kind])}{subject.subtitle && ` · ${subject.subtitle}`}</p></div>
        {onAddFact && <div className="actions"><button type="button" className="primary small" onClick={onAddFact}><Icon name="plus" size={16} />{t('addFact')}</button></div>}
      </div>
      {(details.length > 0 || links.length > 0) && <dl className="kv-keyfacts">
        {details.map(([label, fact]) => <div key={label}><dt>{t(label)}</dt><dd><FactValue fact={fact} language={language} /></dd></div>)}
        {links.map(([label, key]) => <div key={label}><dt>{t(label)}</dt><dd><button type="button" className="link-button" onClick={() => actions.onOpenSubject?.(key)}>{records.get(key)!.title}</button></dd></div>)}
      </dl>}
      {contacts.length > 0 && <div className="kv-contacts"><span>{t('contactsHere')}:</span>{contacts.map(person => <button type="button" key={person.key} className="kv-person" onClick={() => onOpenPerson(person.key)}>
        <span className="kv-initials" aria-hidden="true">{initials(person.title)}</span>{person.title}</button>)}</div>}
    </header>
    <div className="toolbar">
      <label className="search-field"><Icon name="search" size={16} /><span className="sr-only">{t('searchIn')}</span><input type="search" value={query} placeholder={t('searchIn')} onChange={event => setQuery(event.target.value)} /></label>
      {/* Only shown when there is something to narrow to; otherwise it would be a dead control. */}
      {attention > 0 && <div className="segmented" role="group" aria-label={t('answers')}>
        <button type="button" aria-pressed={!onlyReview} onClick={() => setOnlyReview(false)}>{t('allFacts')} <span>{facts.length}</span></button>
        <button type="button" aria-pressed={onlyReview} onClick={() => setOnlyReview(true)}>{t('onlyReview')} <span>{attention}</span></button>
      </div>}
    </div>
    <div className="kv-body">
      <nav className="kv-toc" aria-label={t('answers')}>{grouped.map(section => <a key={section.section} href={`#section-${section.section}`}>
        <span>{t(`section_${section.section}` as ScreenLabel)}</span><small>{section.attention > 0 && <span className="dot" aria-label={t('toReview')} />}{section.count}</small></a>)}
        {showAlso && <a href="#section-also"><span>{t('alsoApplies')}</span><small>{also.length}</small></a>}
      </nav>
      <div className="kv-sections">
        {!grouped.length && !showAlso && <div className="card empty-state">{t('noMatches')}</div>}
        {grouped.map(section => <section className="card kv-section" id={`section-${section.section}`} key={section.section}>
          <header className="card-head"><h2>{t(`section_${section.section}` as ScreenLabel)} <span className="count">{section.count}</span></h2></header>
          {section.topics.map(topic => <div className="kv-topic" key={topic.topic}>
            {section.topics.length > 1 && <h3>{topicLabel(language, topic.topic, records.get(`topics.${topic.topic}`)?.title ?? topic.topic)}</h3>}
            <ul className="kv-facts">{topic.facts.map(fact => <FactRow key={fact.key} fact={fact} records={records} language={language}
              open={opened.has(fact.key)} onToggle={() => toggle(fact.key)} actions={actions} />)}</ul>
          </div>)}
        </section>)}
        {showAlso && <section className="card kv-section" id="section-also">
          <header className="card-head"><h2>{t('alsoApplies')} <span className="count">{also.length}</span></h2></header>
          <p className="kv-section-help">{t('alsoAppliesHelp')}</p>
          <ul className="kv-facts">{also.map(fact => <FactRow key={fact.key} fact={fact} records={records} language={language} showSubject
            open={opened.has(fact.key)} onToggle={() => toggle(fact.key)} actions={actions} />)}</ul>
        </section>}
      </div>
    </div>
  </article>
}
