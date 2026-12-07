import { formatDuration } from './format'
import type { Language } from './i18n'
import type { PreparationProgress as Progress } from './types'
import './processing.css'

export default function PreparationProgress({ progress, language }: {
  progress: Progress | null; language: Language
}) {
  const de = language === 'de'
  const stages = [
    ['preparing', de ? 'Datei und Firmenwissen lesen' : 'Read file and company knowledge'],
    ['proposing', de ? 'Fragen erkennen und Antworten vorschlagen' : 'Find questions and propose answers'],
    ['correcting', de ? 'Entwurf prüfen und korrigieren' : 'Inspect and correct the draft'],
    ['verifying', de ? 'Antworten und Platzierung überprüfen' : 'Verify answers and their placement'],
    ['review', de ? 'Prüfbare Vorschläge vorbereiten' : 'Prepare suggestions for review'],
  ]
  const currentStage = progress?.stage === 'interpreting' ? 'proposing'
    : progress?.stage === 'validating' ? 'verifying' : progress?.stage
  const stopped = progress?.state === 'failed' || progress?.state === 'canceled'
  const activeIndex = stopped ? -1 : currentStage === 'complete' ? stages.length : stages.findIndex(([stage]) => stage === currentStage)
  const activities = {
    upload: de ? 'Datei wird übertragen.' : 'Uploading questionnaire.',
    knowledge: de ? 'Aktuelles Firmenwissen und Zuständigkeiten werden geladen.' : 'Loading current company knowledge and responsibilities.',
    document: de ? 'Tabellen, Absätze und mögliche Antwortstellen werden gelesen.' : 'Reading tables, paragraphs and possible answer locations.',
    rendering: de ? 'Seitenbilder werden für das Layoutverständnis vorbereitet.' : 'Preparing page pictures so the AI can understand the layout.',
    interpretation: de ? 'Die KI erkennt Fragen und schlägt belegte Antworten vor.' : 'The AI is finding questions and proposing supported answers.',
    draft_inspection: de ? 'Die KI prüft den vorläufig ausgefüllten Entwurf und korrigiert ihre Vorschläge.' : 'The AI is inspecting the provisional filled draft and correcting its proposals.',
    verification: de ? 'Die KI prüft Bedeutung, Belege und tatsächliche Platzierung jeder vorgeschlagenen Antwort.' : 'The AI is checking the meaning, evidence and actual placement of each proposed answer.',
    answers: de ? 'Quellen, Gültigkeit, Antwortstellen und Bedingungen werden geprüft.' : 'Checking sources, eligibility, answer locations and conditions.',
    review: de ? 'Vorschläge und Hinweise werden für die Prüfung zusammengestellt.' : 'Collecting suggestions and notes for your review.',
  }
  return <div className="preparation-progress">
    <ol aria-label={de ? 'Verarbeitungsschritte' : 'Processing stages'}>{stages.map(([stage, label], index) =>
      <li key={stage} className={index < activeIndex ? 'done' : index === activeIndex ? 'current' : 'waiting'} aria-current={index === activeIndex ? 'step' : undefined}>
        <span className="stage-marker" aria-hidden="true">{index < activeIndex ? '✓' : index + 1}</span><span>{label}</span>
        {index < activeIndex && <span className="sr-only">{de ? 'Abgeschlossen' : 'Completed'}</span>}
      </li>)}
    </ol>
    <div className="processing-activity" role={progress?.state === 'failed' ? 'alert' : 'status'}>
      <p>{progress?.state === 'failed'
        ? de ? 'Die KI-Vorbereitung ist fehlgeschlagen. Ein nutzbares Analyseergebnis liegt nicht vor.' : 'AI preparation failed. No usable analysis result is available.'
        : progress?.state === 'canceled'
          ? de ? 'Die Vorbereitung wurde abgebrochen.' : 'Preparation was canceled.'
          : progress ? activities[progress.activity] : de ? 'Vorbereitung wird gestartet.' : 'Starting preparation.'}</p>
    </div>
  </div>
}

/** While the AI prepares: what is happening, for how long, and a way to stop. No file is written yet. */
export function PreparingScreen({ language, filename, seconds, progress, title, note, cancelLabel, onCancel }: {
  language: Language; filename?: string; seconds: number; progress: Progress | null
  title: string; note: string; cancelLabel: string; onCancel: () => void
}) {
  return <section className="flow-page preparing-page">
    <div className="card preparing-card">
      <header className="preparing-head">
        <span className="spinner" aria-hidden="true" />
        <div><h1>{title}</h1>{filename && <p className="muted">{filename}</p>}</div>
        <p className="preparing-time" aria-live="off"><small>{language === 'de' ? 'Bisher' : 'Elapsed'}</small>{formatDuration(seconds, language)}</p>
      </header>
      <PreparationProgress progress={progress} language={language} />
      <footer className="preparing-foot"><p>{note}</p><button className="secondary" type="button" onClick={onCancel}>{cancelLabel}</button></footer>
    </div>
  </section>
}
