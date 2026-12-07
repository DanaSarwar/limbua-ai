import { useEffect, useRef, useState } from 'react'
import { loadLearning, proposeLearning } from './api'
import type { Language } from './i18n'
import type { HolderSwitch, LearningItem, LearningPlan } from './types'
import type { EditorIdentity } from './admin/model'

const labels = {
  en: {
    title: 'Learn from this questionnaire', reading: 'Reading your changes…',
    help: 'Limbua AI suggests what Knowledge could learn. You decide each suggestion in Knowledge → To review; nothing is saved before that.',
    nothing: 'You kept the suggested answers. There is nothing new to learn.',
    engine: 'Suggested', yours: 'You wrote', empty: 'blank', newMeaning: 'New kind of question',
    explain: 'Explain', explainPlaceholder: 'Why did you change it? For example: “for procedures we always write PROVIDED and attach the PDF”',
    readAgain: 'Read again with my explanation',
    review: (count: number) => `Review ${count} in To review`, open: 'still to decide', saved: (count: number) => `${count} already saved to Knowledge.`,
    others: 'Not learned', kept: 'answers kept', neverLearned: 'never learned (signatures, bank details, dates)',
    waiting: 'removed (not learned yet)', failed: 'The changes could not be read.', retry: 'Try again',
    outcome: { known: 'Already in Knowledge', not_learned: 'Only for this questionnaire', refused: 'Not saved' },
    contacts: 'Contacts', undo: 'You can undo this in History.', close: 'Close',
    general: 'Anything else Knowledge should know?',
    generalPlaceholder: 'For example: “Alex has a new mobile number” or “Sam is also our 24/7 contact”. It becomes a suggestion in To review.',
  },
  de: {
    title: 'Aus diesem Fragebogen lernen', reading: 'Ihre Änderungen werden gelesen…',
    help: 'Limbua AI schlägt vor, was Knowledge lernen kann. Sie entscheiden jeden Vorschlag unter Knowledge → Zu prüfen; vorher wird nichts gespeichert.',
    nothing: 'Sie haben die vorgeschlagenen Antworten übernommen. Es gibt nichts Neues zu lernen.',
    engine: 'Vorschlag', yours: 'Ihre Antwort', empty: 'leer', newMeaning: 'Neue Art von Frage',
    explain: 'Erklären', explainPlaceholder: 'Warum haben Sie es geändert? Zum Beispiel: „Bei Verfahren schreiben wir PROVIDED und hängen das PDF an“',
    readAgain: 'Mit meiner Erklärung neu lesen',
    review: (count: number) => `${count} unter „Zu prüfen“ ansehen`, open: 'noch zu entscheiden', saved: (count: number) => `${count} bereits in Knowledge gespeichert.`,
    others: 'Nicht gelernt', kept: 'Antworten übernommen', neverLearned: 'nie gelernt (Unterschriften, Bankdaten, Datum)',
    waiting: 'gelöscht (noch nicht gelernt)', failed: 'Die Änderungen konnten nicht gelesen werden.', retry: 'Erneut versuchen',
    outcome: { known: 'Schon in Knowledge', not_learned: 'Nur für diesen Fragebogen', refused: 'Nicht gespeichert' },
    contacts: 'Kontakte', undo: 'Rückgängig über den Verlauf.', close: 'Schließen',
    general: 'Soll Knowledge noch etwas wissen?',
    generalPlaceholder: 'Zum Beispiel: „Alex hat eine neue Handynummer“ oder „Sam ist auch unser 24/7-Kontakt“. Daraus wird ein Vorschlag unter „Zu prüfen“.',
  },
}


/** After export: what the employee changed and what Limbua AI suggests learning. Deciding happens in To review. */
export default function LearningPanel({ reviewId, language, editorIdentity, onRead, onReview }: {
  reviewId: string; language: Language; editorIdentity: EditorIdentity
  onRead: () => void; onReview: () => void
}) {
  const text = labels[language]
  const [plan, setPlan] = useState<LearningPlan | null>(null)
  const [notes, setNotes] = useState<Record<string, string>>({})
  const [explaining, setExplaining] = useState<Set<string>>(new Set())
  const [state, setState] = useState<'reading' | 'ready' | 'failed'>('reading')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState<HolderSwitch[]>([])
  const started = useRef(false)

  // A switch to another current holder is saved right away; a small notice says so (developer, 2026-11-29).
  useEffect(() => {
    if (!notice.length) return
    const timer = setTimeout(() => setNotice([]), 9000)
    return () => clearTimeout(timer)
  }, [notice])

  async function read(withNotes: Record<string, string>) {
    setState('reading'); setError('')
    try {
      const next = await proposeLearning(reviewId, withNotes, editorIdentity)
      setPlan(next); setState('ready'); setNotice(next.switched ?? [])
      onRead()      // the To review count now includes these suggestions
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : text.failed); setState('failed')
    }
  }

  // Reading saves nothing to Knowledge, so it starts on its own right after export.
  // Suggestions already read for this export are kept on the server and shown again
  // without a new model request (for example after leaving and reopening this screen).
  useEffect(() => {
    if (started.current) return
    started.current = true
    void (async () => {
      try {
        const kept = await loadLearning(reviewId)
        if (kept) { setPlan(kept); setState('ready'); return }
      } catch { /* fall through to a fresh reading */ }
      await read({})
    })()
  }, [])

  const toggle = (set: Set<string>, id: string) => { const next = new Set(set); if (next.has(id)) next.delete(id); else next.add(id); return next }
  const suggested = plan?.items.filter(item => item.outcome === 'save' && item.status === 'open') ?? []
  const switches = plan?.switches ?? []
  const toDecide = suggested.length + switches.filter(item => item.status === 'open').length
  const saved = plan?.items.filter(item => item.status === 'saved').length ?? 0
  const others = plan?.items.filter(item => item.outcome !== 'save' && item.status === 'open') ?? []
  const hasNotes = Object.values(notes).some(note => note.trim())
  const row = (item: LearningItem) => <LearningRow key={item.id} item={item} text={text} explaining={explaining.has(item.id)}
    note={notes[item.id] ?? ''} onExplain={() => setExplaining(toggle(explaining, item.id))} onNote={value => setNotes({ ...notes, [item.id]: value })} />

  return <section className="export-card learning-panel" aria-labelledby="learning-title" aria-busy={state === 'reading'}>
    {notice.length > 0 && <div className="learning-toast" role="status">
      <div>{notice.map(item => <p key={item.id}>✓ {item.summary}</p>)}<small>{text.undo}</small></div>
      <button type="button" className="text-button" aria-label={text.close} onClick={() => setNotice([])}>×</button>
    </div>}
    <h2 id="learning-title">{text.title}{toDecide > 0 && <span className="count">{toDecide}</span>}</h2>
    {state === 'reading' && <p className="learning-status" role="status"><span className="spinner" aria-hidden="true" />{text.reading}</p>}
    {state === 'failed' && <p className="learning-error" role="alert">{error} <button type="button" className="text-button" onClick={() => void read(notes)}>{text.retry}</button></p>}
    {plan && state === 'ready' && <>
      {plan.items.length === 0 && switches.length === 0 ? <p className="export-card-help">{text.nothing}</p>
        : toDecide > 0 && <p className="export-card-help">{text.help}</p>}
      {switches.length > 0 && <div className="learning-switches"><h3>{text.contacts}</h3>
        <ul>{switches.map(item => <li key={item.id} className={item.status === 'saved' ? 'saved' : undefined}>
          {item.status === 'saved' ? '✓ ' : ''}{item.summary}</li>)}</ul></div>}
      {saved > 0 && <p className="learning-saved" role="status">✓ {text.saved(saved)}</p>}
      {suggested.length > 0 && <ul className="learning-list">{suggested.map(row)}</ul>}
      {others.length > 0 && <details className="learning-others" open={suggested.length === 0}>
        <summary>{text.others} <span className="count">{others.length}</span></summary>
        <ul className="learning-list">{others.map(row)}</ul>
      </details>}
      {(plan.note_messages ?? []).length > 0 && <ul className="learning-note-messages" role="status">
        {(plan.note_messages ?? []).map(message => <li key={message}>{message}</li>)}</ul>}
      {saved === 0 && <label className="learning-general">{text.general}
        <textarea className="learning-note" rows={2} maxLength={1000} value={notes.general ?? ''} placeholder={text.generalPlaceholder}
          onChange={event => setNotes({ ...notes, general: event.target.value })} /></label>}
      <p className="learning-counts">
        {plan.unchanged > 0 && <span>{plan.unchanged} {text.kept}</span>}
        {plan.never_learned > 0 && <span>{plan.never_learned} {text.neverLearned}</span>}
        {plan.waiting > 0 && <span>{plan.waiting} {text.waiting}</span>}
      </p>
      <div className="learning-actions">
        {hasNotes && saved === 0 && <button type="button" className="secondary" onClick={() => void read(notes)}>{text.readAgain}</button>}
        {toDecide > 0 && <button type="button" className="primary" onClick={onReview}>{text.review(toDecide)}</button>}
      </div>
    </>}
  </section>
}

function LearningRow({ item, text, explaining, note, onExplain, onNote }: {
  item: LearningItem; text: typeof labels.en; explaining: boolean; note: string
  onExplain: () => void; onNote: (value: string) => void
}) {
  const muted = item.outcome !== 'save'
  return <li className={`learning-row${muted ? ' muted' : ''}`}>
    <div className="learning-row-head">
      <strong>{item.question}</strong>
      {muted && <span className="learning-outcome">{item.outcome === 'not_learned' ? item.summary : text.outcome[item.outcome as keyof typeof text.outcome]}</span>}
    </div>
    <p className="learning-values">
      <span><em>{text.engine}</em>{item.engine_answer || <i>{text.empty}</i>}</span>
      <span aria-hidden="true">→</span>
      <span><em>{text.yours}</em>{item.employee_answer}</span>
    </p>
    <p className="learning-summary">{item.new_meaning && <span className="learning-new">{text.newMeaning}</span>}{item.outcome === 'save' || item.outcome === 'refused' ? item.summary : item.reason}</p>
    <button type="button" className="text-button learning-explain" aria-expanded={explaining} onClick={onExplain}>{text.explain}</button>
    {explaining && <textarea className="learning-note" rows={2} maxLength={1000} value={note} placeholder={text.explainPlaceholder}
      onChange={event => onNote(event.target.value)} />}
  </li>
}
