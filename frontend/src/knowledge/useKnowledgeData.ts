import { useEffect, useMemo, useState } from 'react'
import { getKnowledge, loadLearningSuggestions } from '../api'
import type { LearningSuggestion } from '../types'
import { reviewItems, subjectFacts, type KnowledgeEntry, type KnowledgeSnapshot } from './model'

/** Loads the Knowledge snapshot and the open learning suggestions once for the whole app (the sidebar
 *  needs the To review count) and again whenever `refreshSignal` changes after a save. */
export function useKnowledgeData(refreshSignal: number) {
  const [snapshot, setSnapshot] = useState<KnowledgeSnapshot | null>(null)
  const [learning, setLearning] = useState<LearningSuggestion[]>([])
  const [loading, setLoading] = useState(true)
  const [failed, setFailed] = useState(false)
  async function refresh() {
    setLoading(true); setFailed(false)
    try { setSnapshot(await getKnowledge()) } catch { setFailed(true) } finally { setLoading(false) }
    // Suggestions are extra: if they cannot be loaded, Knowledge itself still works.
    try { setLearning(await loadLearningSuggestions()) } catch { setLearning([]) }
  }
  useEffect(() => { void refresh() }, [refreshSignal])
  const records = useMemo(() => new Map([...(snapshot?.records ?? []), ...(snapshot?.entries ?? [])].map(item => [item.key, item])), [snapshot])
  const factsBySubject = useMemo(() => subjectFacts(records), [records])
  const toReview = useMemo(() => reviewItems(snapshot?.records ?? []), [snapshot])
  const people = useMemo(() => (snapshot?.entries ?? []).filter((entry): entry is KnowledgeEntry => entry.kind === 'employee'), [snapshot])
  return { snapshot, loading, failed, refresh, records, owners: snapshot?.fact_owners ?? {}, factsBySubject, toReview, learning, people }
}
export type KnowledgeData = ReturnType<typeof useKnowledgeData>
