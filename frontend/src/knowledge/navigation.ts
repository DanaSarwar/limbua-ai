import { useState } from 'react'
import type { KnowledgeRecord } from './model'

export type ListView = 'entities' | 'sites' | 'products' | 'certifications' | 'people' | 'sources' | 'advanced'
/** Where the reader is in Knowledge. */
export type Route = { view: 'home' } | { view: 'review'; tab?: 'learning' } | { view: 'list'; list: ListView }
  | { view: 'subject'; key: string; fact?: string } | { view: 'person'; key: string } | { view: 'document'; key: string }
  | { view: 'certification'; key: string } | { view: 'record'; key: string }

/** The sidebar entries of Knowledge, in their order. */
export const knowledgeNav = ['home', 'review', 'entities', 'sites', 'products', 'certifications', 'people', 'sources', 'advanced'] as const
export type KnowledgeNavKey = typeof knowledgeNav[number]

const subjectKinds = new Set(['entities', 'sites', 'products'])

/** The page that shows one record best: its company/product page, its person, or its document. */
export function routeFor(record: KnowledgeRecord, owners: Record<string, string>): Route {
  if (subjectKinds.has(record.kind)) return { view: 'subject', key: record.key }
  if (record.kind === 'sources') return { view: 'document', key: record.key }
  if (record.kind === 'certifications') return { view: 'certification', key: record.key }
  if (record.kind === 'employee') return { view: 'person', key: record.key }
  if (record.kind === 'facts') {
    const owner = owners[record.key]
    if (owner?.startsWith('views.employees.')) return { view: 'person', key: owner }
    const subject = record.related.subject?.[0]
    if (subject && subjectKinds.has(subject.split('.')[0])) return { view: 'subject', key: subject, fact: record.key }
  }
  return { view: 'record', key: record.key }
}

/** Which sidebar entry a page belongs to, so the sidebar can show where the reader is. */
export function navKeyFor(route: Route, records: Map<string, KnowledgeRecord>): KnowledgeNavKey {
  switch (route.view) {
    case 'home': return 'home'
    case 'review': return 'review'
    case 'list': return route.list
    case 'subject': return (records.get(route.key)?.kind as KnowledgeNavKey | undefined) ?? 'entities'
    case 'person': return 'people'
    case 'document': return 'sources'
    case 'certification': return 'certifications'
    case 'record': return 'advanced'
  }
}

/** The route a sidebar entry opens. */
export function routeForNav(key: KnowledgeNavKey): Route {
  if (key === 'home' || key === 'review') return { view: key }
  return { view: 'list', list: key }
}

/** Knowledge navigation with a Back path: opening a page from another page remembers where the reader came from. */
export function useKnowledgeNavigation() {
  const [route, setRoute] = useState<Route>({ view: 'home' })
  const [trail, setTrail] = useState<Route[]>([])
  const toTop = () => { if (typeof window !== 'undefined') window.scrollTo(0, 0) }
  return {
    route,
    canGoBack: trail.length > 0,
    /** Open a page from the current one; Back returns here. */
    go(next: Route) {
      setTrail(current => [...current, route]); setRoute(next)
      if (next.view !== 'subject' || !next.fact) toTop()
    },
    /** Return along the path the reader came. */
    back() { setRoute(trail.at(-1) ?? { view: 'home' }); setTrail(current => current.slice(0, -1)); toTop() },
    /** Start fresh from the sidebar or from a questionnaire link. */
    reset(next: Route) { setTrail([]); setRoute(next); if (next.view !== 'subject' || !next.fact) toTop() },
  }
}
export type KnowledgeNavigation = ReturnType<typeof useKnowledgeNavigation>
