import { useState } from 'react'
import { keepLearningSuggestionHere, previewLearningSuggestion, saveLearningSuggestion, sendKnowledgeNote } from '../api'
import type { EditorIdentity } from '../admin/model'
import { formatDayFirst } from '../format'
import type { Language } from '../i18n'
import type { LearningSuggestion } from '../types'
import Icon from '../ui/Icon'

const labels = {
  en: {
    empty: 'No suggestions from questionnaires. After an export, Limbua AI suggests here what Knowledge could learn from your changes.',
    from: 'From', seenIn: (count: number) => `Changed the same way in ${count} questionnaires`,
    noQuestion: 'Question without its own text', engine: 'Suggested', yours: 'You wrote', blank: 'blank',
    newMeaning: 'New kind of question', why: 'Why', of: 'of',
    saveAll: 'Save for all forms', change: 'Change', onlyHere: 'Only this questionnaire', dontSave: "Don't save", notSaved: 'Not saved.', skip: 'Skip',
    answer: 'Answer for all future questionnaires', check: 'Check', cancel: 'Cancel',
    confirmTitle: 'Check before saving',
    confirmHelp: 'From now on, every questionnaire will use this answer. Check that it is right and meant for all future forms.',
    answers: 'Will answer', replacesOld: (value: string) => `Replaces "${value}". The old answer stays in History.`,
    newQuestion: (label: string) => `Adds a new kind of question: "${label}".`,
    confirm: 'Confirm and save', back: 'Back', saving: 'Saving…',
    saved: 'Saved to Knowledge. You can undo it in History.', keptHere: 'Kept for that questionnaire only. Nothing was saved.',
    notSavable: 'This answer cannot be saved', failed: 'Something went wrong',
    noteTitle: 'Tell Knowledge something', noteHelp: 'Write what changed in your own words. Limbua AI turns it into suggestions below; nothing is saved before you confirm.',
    notePlaceholder: 'For example: “Alex Example has a new mobile number: +49 …” or “Sam is also our 24/7 contact”',
    noteSend: 'Make suggestions', noteReading: 'Reading your note…',
    noteDone: (count: number) => count ? `${count} ${count === 1 ? 'suggestion' : 'suggestions'} added below.` : 'No lasting change found in the note.',
  },
  de: {
    empty: 'Keine Vorschläge aus Fragebögen. Nach einem Export schlägt Limbua AI hier vor, was Knowledge aus Ihren Änderungen lernen kann.',
    from: 'Aus', seenIn: (count: number) => `In ${count} Fragebögen gleich geändert`,
    noQuestion: 'Frage ohne eigenen Text', engine: 'Vorschlag', yours: 'Ihre Antwort', blank: 'leer',
    newMeaning: 'Neue Art von Frage', why: 'Warum', of: 'von',
    saveAll: 'Für alle Formulare speichern', change: 'Ändern', onlyHere: 'Nur dieser Fragebogen', dontSave: 'Nicht speichern', notSaved: 'Nicht gespeichert.', skip: 'Überspringen',
    answer: 'Antwort für alle künftigen Fragebögen', check: 'Prüfen', cancel: 'Abbrechen',
    confirmTitle: 'Vor dem Speichern prüfen',
    confirmHelp: 'Ab jetzt verwenden alle Fragebögen diese Antwort. Prüfen Sie, dass sie stimmt und für alle künftigen Formulare gilt.',
    answers: 'Antwortet', replacesOld: (value: string) => `Ersetzt „${value}“. Die alte Antwort bleibt im Verlauf.`,
    newQuestion: (label: string) => `Fügt eine neue Art von Frage hinzu: „${label}“.`,
    confirm: 'Bestätigen und speichern', back: 'Zurück', saving: 'Wird gespeichert…',
    saved: 'In Knowledge gespeichert. Rückgängig über den Verlauf.', keptHere: 'Nur für diesen Fragebogen behalten. Nichts wurde gespeichert.',
    notSavable: 'Diese Antwort kann nicht gespeichert werden', failed: 'Etwas ist schiefgelaufen',
    noteTitle: 'Knowledge etwas mitteilen', noteHelp: 'Schreiben Sie in eigenen Worten, was sich geändert hat. Limbua AI macht daraus Vorschläge; gespeichert wird erst nach Ihrer Bestätigung.',
    notePlaceholder: 'Zum Beispiel: „Alex Example hat eine neue Handynummer: +49 …“ oder „Sam ist auch unser 24/7-Kontakt“',
    noteSend: 'Vorschläge erstellen', noteReading: 'Notiz wird gelesen…',
    noteDone: (count: number) => count ? `${count} ${count === 1 ? 'Vorschlag' : 'Vorschläge'} unten hinzugefügt.` : 'Keine dauerhafte Änderung in der Notiz gefunden.',
  },
}

type Step = { kind: 'view' } | { kind: 'changing'; answer: string } | { kind: 'confirming'; plan: LearningSuggestion; answer: string | null }

/** To review → From questionnaires: one suggestion in focus with Save for all forms, Change, Only this questionnaire and Skip. */
export default function LearningQueue({ items, language, editorIdentity, onDecided }: {
  items: LearningSuggestion[]; language: Language; editorIdentity: EditorIdentity
  onDecided: () => void
}) {
  return <>
    <NoteBox language={language} editorIdentity={editorIdentity} onAdded={onDecided} />
    <SuggestionQueue items={items} language={language} editorIdentity={editorIdentity} onDecided={onDecided} />
  </>
}

/** A note to Knowledge in the employee's own words: its lasting facts become suggestions below. */
function NoteBox({ language, editorIdentity, onAdded }: {
  language: Language; editorIdentity: EditorIdentity; onAdded: () => void
}) {
  const text = labels[language]
  const [note, setNote] = useState('')
  const [state, setState] = useState<'idle' | 'reading'>('idle')
  const [messages, setMessages] = useState<string[]>([])
  const [error, setError] = useState('')
  async function send() {
    setState('reading'); setError(''); setMessages([])
    try {
      const result = await sendKnowledgeNote(note.trim(), editorIdentity)
      setMessages([text.noteDone(result.suggested), ...result.messages]); setNote(''); onAdded()
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : text.failed)
    } finally { setState('idle') }
  }
  return <section className="card learning-note-box" aria-labelledby="learning-note-title">
    <h2 id="learning-note-title">{text.noteTitle}</h2>
    <p className="export-card-help">{text.noteHelp}</p>
    <textarea rows={3} maxLength={2000} value={note} placeholder={text.notePlaceholder} onChange={event => setNote(event.target.value)} />
    {error && <p className="learning-error" role="alert">{error}</p>}
    {messages.length > 0 && <ul className="learning-note-messages" role="status">{messages.map(message => <li key={message}>{message}</li>)}</ul>}
    <div className="learning-actions">
      <button type="button" className="primary" disabled={state === 'reading' || note.trim().length < 3} onClick={() => void send()}>
        {state === 'reading' ? text.noteReading : text.noteSend}</button>
    </div>
  </section>
}

/** The open suggestions, one in focus. */
function SuggestionQueue({ items, language, editorIdentity, onDecided }: {
  items: LearningSuggestion[]; language: Language; editorIdentity: EditorIdentity; onDecided: () => void
}) {
  const text = labels[language]
  const [index, setIndex] = useState(0)
  const [step, setStep] = useState<Step>({ kind: 'view' })
  const [working, setWorking] = useState(false)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  if (!items.length) return <div className="card kv-queue-empty"><Icon name="check" size={34} /><p>{text.empty}</p>{notice && <p className="notice">{notice}</p>}</div>
  // A decided suggestion leaves the list; the same position then shows the next one.
  const position = Math.min(index, items.length - 1)
  const item = items[position]
  const open = (number: number) => { setIndex(number); setStep({ kind: 'view' }); setError(''); setNotice('') }
  // A note from To review belongs to no questionnaire: declining it simply saves nothing.
  const fromNote = item.batch_id.startsWith('note-')

  async function act(work: () => Promise<unknown>, message: string) {
    setWorking(true); setError('')
    try {
      await work(); setNotice(message); setStep({ kind: 'view' }); onDecided()
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : text.failed)
    } finally { setWorking(false) }
  }

  async function checkChanged(answer: string) {
    setWorking(true); setError('')
    try {
      const plan = await previewLearningSuggestion(item, answer)
      if (plan.outcome === 'save') setStep({ kind: 'confirming', plan, answer })
      else setError(`${text.notSavable}: ${plan.summary}`)
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : text.failed)
    } finally { setWorking(false) }
  }

  return <div className="kv-queue">
    <section className="card kv-queue-list" aria-label={text.from}>
      <ol>{items.map((suggestion, number) => <li key={`${suggestion.batch_id}.${suggestion.id}`}>
        <button type="button" className="kv-queue-item" aria-current={number === position || undefined} onClick={() => open(number)}>
          <strong>{suggestion.question || text.noQuestion}</strong>
          <small>{suggestion.questionnaire}{suggestion.repeats.length > 0 && ` · ${text.seenIn(suggestion.repeats.length + 1)}`}</small>
        </button>
      </li>)}</ol>
    </section>
    <section className="card kv-focus" aria-live="polite">
      <div className="kv-focus-top"><span>{position + 1} {text.of} {items.length} · {text.from} {item.questionnaire} · {formatDayFirst(item.read_at.slice(0, 10))}</span>
        {item.new_meaning && <span className="chip">{text.newMeaning}</span>}</div>
      <h2>{item.question || text.noQuestion}</h2>
      {item.repeats.length > 0 && <p className="kv-why"><Icon name="check" size={17} /><span>{text.seenIn(item.repeats.length + 1)}: {[item.questionnaire, ...item.repeats.map(repeat => repeat.questionnaire)].join(', ')}</span></p>}
      <p className="learning-values">
        <span><em>{text.engine}</em>{item.engine_answer || <i>{text.blank}</i>}</span>
        <span aria-hidden="true">→</span>
        <span><em>{text.yours}</em>{item.employee_answer}</span>
      </p>
      <div className="kv-detail-block"><p>{item.summary}</p>
        {item.reason && <p className="learning-confirm-why"><em>{text.why}</em> {item.reason}</p>}</div>

      {step.kind === 'changing' && <form className="learning-change" onSubmit={event => { event.preventDefault(); void checkChanged(step.answer) }}>
        <label>{text.answer}<input value={step.answer} maxLength={1000} autoFocus onChange={event => setStep({ kind: 'changing', answer: event.target.value })} /></label>
        <div className="learning-actions">
          <button type="button" className="secondary" disabled={working} onClick={() => { setError(''); setStep({ kind: 'view' }) }}>{text.cancel}</button>
          <button type="submit" className="primary" disabled={working || !step.answer.trim()}>{text.check}</button>
        </div>
      </form>}

      {step.kind === 'confirming' && <div className="learning-confirm" role="group" aria-labelledby="learning-confirm-title">
        <h3 id="learning-confirm-title">{text.confirmTitle}</h3>
        <p className="export-card-help">{text.confirmHelp}</p>
        {step.plan.kind === 'holder' ? <p>{step.plan.summary}</p> : <p><em>{text.answers}</em> {step.plan.employee_answer}</p>}
        {step.plan.new_meaning && <p>{text.newQuestion(step.plan.new_meaning)}</p>}
        {step.plan.replaces && <p>{text.replacesOld(step.plan.replaces)}</p>}
        <div className="learning-actions">
          <button type="button" className="secondary" disabled={working} onClick={() => setStep({ kind: 'view' })}>{text.back}</button>
          <button type="button" className="primary" disabled={working}
            onClick={() => void act(() => saveLearningSuggestion(item, step.answer, editorIdentity), text.saved)}>{working ? text.saving : text.confirm}</button>
        </div>
      </div>}

      {error && <p className="learning-error" role="alert">{error}</p>}
      {notice && <p className="notice" role="status" style={{ marginTop: 16 }}>{notice}</p>}
      {step.kind === 'view' && <div className="kv-focus-actions">
        <button type="button" className="primary" disabled={working} onClick={() => { setNotice(''); setStep({ kind: 'confirming', plan: item, answer: null }) }}><Icon name="check" size={16} />{text.saveAll}</button>
        {item.kind !== 'holder' && <button type="button" className="secondary" disabled={working} onClick={() => { setNotice(''); setStep({ kind: 'changing', answer: item.employee_answer }) }}><Icon name="edit" size={16} />{text.change}</button>}
        <button type="button" className="secondary" disabled={working}
          onClick={() => void act(() => keepLearningSuggestionHere(item, editorIdentity), fromNote ? text.notSaved : text.keptHere)}>
          {fromNote ? text.dontSave : text.onlyHere}</button>
        <span className="spacer" />
        <button type="button" className="text-button" disabled={items.length < 2} onClick={() => open((position + 1) % items.length)}>{text.skip}<Icon name="arrowRight" size={15} /></button>
      </div>}
    </section>
  </div>
}
