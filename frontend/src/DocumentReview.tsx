import { useEffect, useRef, useState } from 'react'
import { editorSaveStatus, openDocumentEditor, saveEditorDocument } from './api'
import { waitForEditorSave } from './editorSave'
import type { Language } from './i18n'
import PreparationNotes, { preparationNeedsAttention } from './PreparationNotes'
import { reviewCounts, reviewNotes } from './reviewNotes'
import type { Review } from './types'
import Drawer from './ui/Drawer'
import Icon from './ui/Icon'
import './documentReview.css'

type OfficeEditor = { destroyEditor: () => void }
declare global {
  interface Window { DocsAPI?: { DocEditor: new (id: string, config: Record<string, unknown>) => OfficeEditor } }
}

const labels = {
  en: { title: 'Review the questionnaire', suggested: 'suggested', open: 'need your answer', help: 'How to review',
    helpLines: ['Green: a suggestion from Knowledge. Check it.', 'Red: a question that needs your answer.',
      'Click a coloured answer, or open Comments in the editor, to see its source or why it is empty.',
      'Type directly in the document, also into blanks the system missed.',
      'Colours and Limbua AI comments are removed from the file you download. Colours do not update while you type.'],
    details: 'Preparation details', incomplete: 'Not everything was read',
    loading: 'Opening the document…', collecting: 'Sending your changes…',
    saving: 'Saving the document…', saved: 'Saved', next: 'Continue to approval', retry: 'Retry', close: 'Close',
    timeout: 'Saving has not finished. Keep the document open and retry.',
    downTitle: 'The document editor is not running', downText: 'Start it in a terminal, wait until it is ready, then press Retry. This review stays open.',
    errorText: 'The document editor reported an error. Keep the document open and retry.' },
  de: { title: 'Fragebogen prüfen', suggested: 'Vorschläge', open: 'brauchen Ihre Antwort', help: 'So prüfen Sie',
    helpLines: ['Grün: ein Vorschlag aus Knowledge. Bitte prüfen.', 'Rot: eine Frage, die Ihre Antwort braucht.',
      'Eine farbige Antwort anklicken oder im Editor die Kommentare öffnen, um Quelle oder Grund zu sehen.',
      'Direkt im Dokument schreiben, auch in übersehene Leerfelder.',
      'Farben und Limbua-Kommentare werden aus der heruntergeladenen Datei entfernt. Farben ändern sich beim Tippen nicht.'],
    details: 'Details zur Vorbereitung', incomplete: 'Nicht alles wurde gelesen',
    loading: 'Dokument wird geöffnet…', collecting: 'Änderungen werden übertragen…',
    saving: 'Dokument wird gespeichert…', saved: 'Gespeichert', next: 'Weiter zur Freigabe', retry: 'Erneut versuchen', close: 'Schließen',
    timeout: 'Speichern noch nicht abgeschlossen. Dokument geöffnet lassen und erneut versuchen.',
    downTitle: 'Der Dokumenteditor läuft nicht', downText: 'Im Terminal starten, warten bis er bereit ist, dann „Erneut versuchen“. Diese Prüfung bleibt geöffnet.',
    errorText: 'Der Dokumenteditor meldet einen Fehler. Dokument geöffnet lassen und erneut versuchen.' },
}

// The two commands from the README that start the local editor.
const START_COMMANDS = [
  'colima --profile limbua start --cpu 2 --memory 4 --disk 20 --vm-type vz --mount-type virtiofs --activate=false',
  '.venv/bin/python -m scripts.start_onlyoffice --context colima-limbua --app-host host.lima.internal',
]

function loadEditorScript(url: string): Promise<void> {
  if (window.DocsAPI) return Promise.resolve()
  return new Promise((resolve, reject) => {
    const script = document.createElement('script')
    script.src = url
    script.onload = () => resolve()
    script.onerror = () => { script.remove(); reject(new Error('editor-script')) }
    document.head.appendChild(script)
  })
}

/** The review happens in the document itself: suggestions are coloured, each with a comment
 *  that says where it came from or why it is empty. One button saves and continues. */
export default function DocumentReview({ review, language, active, scope, available = true, onContinue, onDirty }: {
  review: Review; language: Language; active: boolean; scope?: string; available?: boolean
  onContinue: (revision: string) => void; onDirty?: () => void
}) {
  const text = labels[language]
  const editor = useRef<OfficeEditor | null>(null)
  const hasChanges = useRef(false)
  const saveCover = useRef<HTMLDivElement>(null)
  const [ready, setReady] = useState(false)
  const [collecting, setCollecting] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [editorDown, setEditorDown] = useState(!available)
  const [attempt, setAttempt] = useState(0)
  const [saved, setSaved] = useState(false)
  const [notesOpen, setNotesOpen] = useState(false)
  const counts = reviewCounts(review)
  const needsAttention = preparationNeedsAttention({ issues: review.diagnostics, coverage: review.coverage_summary,
    excludedLocations: review.excluded_locations, unresolvedQuestions: review.unresolved_questions })

  useEffect(() => {
    let cancelled = false
    setReady(false); setError(''); setSaved(false); setEditorDown(false)
    openDocumentEditor(review.review_id, reviewNotes(review, language)).then(async data => {
      await loadEditorScript(data.script_url)
      if (cancelled || !window.DocsAPI) return
      editor.current = new window.DocsAPI.DocEditor('limbua-document-editor', {
        ...data.config,
        events: {
          onDocumentReady: () => { if (!cancelled) setReady(true) },
          onDocumentStateChange: (event: { data: boolean }) => {
            if (cancelled) return
            if (event.data) { hasChanges.current = true; onDirty?.() }
            setCollecting(event.data)
            setSaved(false)
          },
          onError: () => { if (!cancelled) setError(text.errorText) },
        },
      })
    }).catch(cause => {
      if (cancelled) return
      // An unreachable editor gets the start instructions, other failures their message.
      const message = cause instanceof Error ? cause.message : ''
      if (message === 'editor-script' || /not running|unavailable|not been set up/i.test(message)) setEditorDown(true)
      else setError(message || text.errorText)
    })
    return () => { cancelled = true; editor.current?.destroyEditor(); editor.current = null }
    // The notes are written once, with the draft; a language change must not reopen the editor.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [review.review_id, attempt])

  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => { if (ready && (active || hasChanges.current)) event.preventDefault() }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [active, ready])

  useEffect(() => { if (saving) saveCover.current?.focus() }, [saving])

  async function finishReview() {
    if (!ready || collecting || saving) return
    setSaving(true); setError('')
    try {
      const request = await saveEditorDocument(review.review_id, hasChanges.current)
      const revision = await waitForEditorSave(request.requested_revision, () => editorSaveStatus(review.review_id), text.timeout)
      hasChanges.current = false
      setSaved(true)
      onContinue(revision)
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : text.timeout)
    } finally { setSaving(false) }
  }

  // Quiet while nothing happens; the bar speaks only while saving.
  const status = saving ? text.saving : collecting ? text.collecting : saved ? text.saved : ''
  return <section className="doc-review" aria-label={text.title}>
    <header className="doc-review-bar">
      <div className="doc-review-title">
        <h1 title={review.filename}><span className="sr-only">{text.title}: </span>{review.filename}</h1>
        {scope && <p title={scope}>{scope}</p>}
      </div>
      <ul className="doc-review-legend" aria-label={text.help}>
        <li><i className="swatch suggested" aria-hidden="true" /><strong>{counts.suggested}</strong> {text.suggested}</li>
        <li><i className="swatch attention" aria-hidden="true" /><strong>{counts.open}</strong> {text.open}</li>
      </ul>
      <details className="doc-review-help">
        <summary><Icon name="alert" size={15} />{text.help}</summary>
        <ul>{text.helpLines.map(line => <li key={line}>{line}</li>)}</ul>
      </details>
      <button type="button" className={needsAttention ? 'chip warning doc-review-notes' : 'text-button doc-review-notes'} onClick={() => setNotesOpen(true)}>
        {needsAttention && <Icon name="alert" size={14} />}{needsAttention ? text.incomplete : text.details}
      </button>
      <span className="doc-review-spacer" />
      {status && <p className="doc-review-status" role="status">{status}</p>}
      <button className="primary" type="button" disabled={!ready || collecting || saving} onClick={() => void finishReview()}>
        {saving ? text.saving : text.next}<Icon name="arrowRight" size={16} /></button>
    </header>
    {error && <div className="error-banner doc-review-error" role="alert"><span>{error}</span><button type="button" onClick={() => setAttempt(value => value + 1)}>{text.retry}</button></div>}
    <div className="doc-review-editor">
      {editorDown ? <div className="doc-review-down card">
        <Icon name="alert" size={26} />
        <h2>{text.downTitle}</h2>
        <p>{text.downText}</p>
        <pre>{START_COMMANDS.join('\n')}</pre>
        <button type="button" className="primary" onClick={() => setAttempt(value => value + 1)}>{text.retry}</button>
      </div> : <>
        <div id="limbua-document-editor" />
        {!ready && !error && <p className="doc-review-loading" role="status"><span className="spinner small" />{text.loading}</p>}
        {saving && <div ref={saveCover} className="doc-review-cover" tabIndex={-1} role="status">{text.saving}</div>}
      </>}
    </div>
    {notesOpen && <Drawer title={text.details} closeLabel={text.close} onClose={() => setNotesOpen(false)}>
      <PreparationNotes issues={review.diagnostics} seconds={review.preparation_seconds} requestCount={review.model_request_counts?.total}
        coverage={review.coverage_summary} excludedLocations={review.excluded_locations} unresolvedQuestions={review.unresolved_questions} language={language} />
    </Drawer>}
  </section>
}
