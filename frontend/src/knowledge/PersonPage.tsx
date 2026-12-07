import { useState } from 'react'
import { formatDayFirst } from '../format'
import type { Language } from '../i18n'
import { employeeLabel } from '../admin/employeeLabels'
import Icon from '../ui/Icon'
import { functionLabel, knowledgeLabel } from './labels'
import { assignmentsOf, assignmentState, attributeValues, currentEmployeeFactKeys, type ContactAssignment, type KnowledgeEntry, type KnowledgeRecord } from './model'
import { Crumbs, initials } from './SubjectProfile'
import { screenLabel } from './screenLabels'

const details = ['position', 'phone', 'email'] as const
const stateTone = { current: 'ok', planned: 'info', previous: '' } as const

/** The values of one contact detail, each with the document it comes from. */
function DetailValues({ keys, attribute, records, language, onOpen }: {
  keys: string[]; attribute: string; records: Map<string, KnowledgeRecord>; language: Language; onOpen: (key: string) => void
}) {
  const groups = attributeValues(keys, attribute, records, language)
  if (!groups.length) return <span className="muted">—</span>
  return <>{groups.map((group, index) => {
    const source = records.get(group.factKeys.map(key => records.get(key)?.related.sources?.[0]).find(Boolean) ?? '')
    return <div className="kv-person-value" key={index}>
      <span>{group.value ?? knowledgeLabel(language, 'restricted')}</span>
      {source && <button type="button" className="link-button" onClick={() => onOpen(source.key)}>{source.title}</button>}
    </div>
  })}</>
}

/** Where a responsibility applies, in words. */
function scopeText(assignment: ContactAssignment, records: Map<string, KnowledgeRecord>, language: Language): string {
  if ('valid_from' in assignment) return knowledgeLabel(language, 'sharedDirectory')
  const names = Object.entries(assignment.scope).flatMap(([kind, ids]) => ids.map(id => records.get(`${kind === 'respondents' || kind === 'manufacturers' ? 'entities' : kind}.${id}`)?.title ?? id))
  return names.length ? names.join(' · ') : knowledgeLabel(language, 'generalContext')
}

/** One person: who they are, how to reach them now, and what they are responsible for. */
export default function PersonPage({ person, records, language, asOf, onBack, onOpen, onEdit, onDelete }: {
  person: KnowledgeEntry; records: Map<string, KnowledgeRecord>; language: Language; asOf: string
  onBack: () => void; onOpen: (key: string) => void; onEdit?: () => void; onDelete?: () => void
}) {
  const t = (key: string) => knowledgeLabel(language, key)
  const [opened, setOpened] = useState<Set<string>>(new Set())
  const assignments = assignmentsOf(person)
  const current = currentEmployeeFactKeys(person, asOf)
  const roles = [...new Set(assignments.map(item => item.role))]
  const organizations = [...new Set(assignments.map(item => records.get(`entities.${item.subject.id}`)?.title ?? item.subject.id))]
  const differs = details.some(field => attributeValues(current, field, records, language).length > 1)
  const toggle = (role: string) => setOpened(state => { const next = new Set(state); if (next.has(role)) next.delete(role); else next.add(role); return next })
  // A role's state is its best assignment: current before planned before previous.
  const roleState = (role: string) => {
    const states = assignments.filter(item => item.role === role).map(item => assignmentState(item, asOf))
    return states.includes('current') ? 'current' : states.includes('planned') ? 'planned' : 'previous'
  }
  return <article className="page">
    <header className="kv-profile-head">
      <Crumbs parent={screenLabel(language, 'people')} current={person.title} onBack={onBack} />
      <div className="kv-title-row">
        <div className="kv-person-head">
          <span className="kv-avatar" aria-hidden="true">{initials(person.title)}</span>
          <div><h1>{person.title}</h1>{organizations.length > 0 && <p className="kv-kind">{organizations.join(' · ')}</p>}</div>
        </div>
        <div className="actions">
          {onDelete && <button type="button" className="text-button danger" onClick={onDelete}><Icon name="trash" size={15} />{employeeLabel(language, 'deleteEmployee')}</button>}
          {onEdit && <button type="button" className="secondary small" onClick={onEdit}><Icon name="edit" size={15} />{employeeLabel(language, 'edit')}</button>}
        </div>
      </div>
      {current.length ? <dl className="kv-keyfacts">{details.map(field => <div key={field}><dt>{t(field)}</dt>
        <dd><DetailValues keys={current} attribute={field} records={records} language={language} onOpen={onOpen} /></dd></div>)}</dl>
        : <p className="notice warning" style={{ marginTop: 16 }}>{t('noCurrentContact')}</p>}
      {differs && <p className="notice warning" style={{ marginTop: 12 }}>{t('personDifferences')}</p>}
    </header>
    <section className="card kv-section">
      <header className="card-head"><h2>{screenLabel(language, 'functions')} <span className="count">{roles.length}</span></h2></header>
      <ul className="kv-facts">{roles.map(role => {
        const state = roleState(role)
        const own = assignments.filter(item => item.role === role)
        return <li className={`kv-fact${opened.has(role) ? ' open' : ''}`} key={role}>
          <button type="button" className="kv-fact-row kv-role-row" aria-expanded={opened.has(role)} onClick={() => toggle(role)}>
            <span className="kv-fact-label"><strong>{functionLabel(language, role)}</strong></span>
            <span className="muted">{[...new Set(own.map(item => scopeText(item, records, language)))].join(' · ')}</span>
            <span><span className={`chip ${stateTone[state]}`}>{employeeLabel(language, `${state}Contact` as 'currentContact')}</span></span>
            <Icon name="chevronRight" size={16} />
          </button>
          {opened.has(role) && <div className="kv-fact-detail">{own.map(assignment => <div className="kv-assignment" key={assignment.key}>
            <p className="kv-assignment-dates">{employeeLabel(language, `${assignmentState(assignment, asOf)}Contact` as 'currentContact')}
              {'valid_from' in assignment && ` · ${assignment.valid_from ? `${t('valid_from')} ${formatDayFirst(assignment.valid_from)}` : employeeLabel(language, 'unknownStart')}`}
              {assignment.valid_until && ` · ${t('valid_until')} ${formatDayFirst(assignment.valid_until)}`}
              {assignment.superseded && ` · ${employeeLabel(language, 'superseded')}`}</p>
            <dl className="kv-meta">{[...details, 'availability'].filter(field => attributeValues(assignment.fact_keys, field, records, language).length).map(field => <div key={field}>
              <dt>{t(field)}</dt><dd><DetailValues keys={assignment.fact_keys} attribute={field} records={records} language={language} onOpen={onOpen} /></dd></div>)}</dl>
          </div>)}</div>}
        </li>
      })}</ul>
    </section>
  </article>
}
