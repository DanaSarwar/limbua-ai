import type { ReactNode } from 'react'
import { translate, type Language, type MessageKey } from './i18n'
import type { ExportResult, Review } from './types'
import Icon from './ui/Icon'

const labels = {
  en: { ready: 'Ready to create the file?', saved: 'Document saved', notSaved: 'Save the document in review first', files: 'Supporting files handled',
    filesOpen: 'file requests still need a file or Skip', filesOpenOne: 'file request still needs a file or Skip',
    noFiles: 'No supporting files were requested. Check the original for missed instructions.',
    documentNote: 'The file is made from exactly the document you saved. Our colours and comments are removed.',
    savedReady: 'Your reviewed questionnaire is ready.', back: 'Back to the document', next: 'Next: tell Knowledge what it should learn from your changes.' },
  de: { ready: 'Datei erstellen?', saved: 'Dokument gespeichert', notSaved: 'Dokument zuerst in der Prüfung speichern', files: 'Unterlagen erledigt',
    filesOpen: 'Anforderungen brauchen noch eine Datei oder „Überspringen“', filesOpenOne: 'Anforderung braucht noch eine Datei oder „Überspringen“',
    noFiles: 'Keine Unterlagen angefordert. Das Original auf übersehene Hinweise prüfen.',
    documentNote: 'Die Datei entsteht aus genau dem gespeicherten Dokument. Unsere Farben und Kommentare werden entfernt.',
    savedReady: 'Der geprüfte Fragebogen ist bereit.', back: 'Zurück zum Dokument', next: 'Als Nächstes: festlegen, was Knowledge aus Ihren Änderungen lernt.' },
}

export type ExportCounts = { accepted: number; edited: number; skipped: number; manual: number; preserved: number; notApplicable: number }

/** One readiness line: a tick when done, an open circle while something is missing. */
function Check({ done, children }: { done: boolean; children: ReactNode }) {
  return <li className={done ? 'done' : 'open'}><span aria-hidden="true">{done ? <Icon name="check" size={13} /> : null}</span>{children}</li>
}

/** Final approval: supporting files (and after export, learning) on the left; readiness and the one action on the right. */
export default function ExportScreen({ review, language, documentSaved, attachmentsPending,
  products, respondent, exported, working, canExport, attachments, learning, onExport, onBack, onReset }: {
  review: Review; language: Language; documentSaved: boolean; attachmentsPending: number; products: string; respondent: string
  exported: ExportResult | null; working: boolean; canExport: boolean
  attachments: ReactNode; learning?: ReactNode
  onExport: () => void; onBack: () => void; onReset: () => void
}) {
  const t = (key: MessageKey) => translate(language, key)
  const text = labels[language]
  const hasFiles = review.attachments.length > 0
  const showLearning = Boolean(exported && learning)
  const hasMain = hasFiles || showLearning
  const fileType = review.filename.toLowerCase().endsWith('.xlsx') ? 'XLSX' : 'DOCX'
  return <section className="flow-page export-page">
    <header className={`flow-head${hasMain ? ' left' : ''}`}>
      <h1>{t('approvalTitle')}</h1>
      <p className="export-meta">{[review.filename, products, respondent].filter(Boolean).join(' · ')}</p>
    </header>
    <div className={`export-layout${hasMain ? '' : ' centered'}`}>
      {hasMain && <div className="export-main">
        {showLearning && learning}
        {hasFiles && attachments}
      </div>}
      <aside className="card export-panel" aria-label={t('finalApproval')}>
        {!exported ? <>
          <h2>{text.ready}</h2>
          <ul className="export-checks">
            <Check done={documentSaved}>{documentSaved ? text.saved : text.notSaved}</Check>
            {hasFiles && <Check done={attachmentsPending === 0}>{attachmentsPending ? `${attachmentsPending} ${attachmentsPending === 1 ? text.filesOpenOne : text.filesOpen}` : text.files}</Check>}
          </ul>
          <p className="export-note">{hasFiles ? text.documentNote : `${text.noFiles} ${text.documentNote}`}</p>
          <button className="primary large export-create" type="button" disabled={!canExport} onClick={onExport}>{working ? t('exporting') : t('createFile')}</button>
          <button className="text-button export-back" type="button" onClick={onBack}><Icon name="arrowLeft" size={14} />{text.back}</button>
        </> : <>
          <div className="export-success" role="status"><span aria-hidden="true"><Icon name="check" size={22} /></span><h2>{t('created')}</h2><p>{text.savedReady}</p></div>
          <div className="export-downloads">
            {exported.bundle_url && <a className="primary" href={exported.bundle_url}>{t('attachmentBundle')}</a>}
            <a className={exported.bundle_url ? 'secondary' : 'primary'} href={exported.download_url}>{t('download')} {fileType}</a>
          </div>
          {exported.bundle_url && <p className="export-note">{t('attachmentBundleHelp')}</p>}
          {learning && <p className="export-note">{text.next}</p>}
          <button className="text-button export-back" type="button" onClick={onReset}><Icon name="plus" size={14} />{t('startNew')}</button>
        </>}
      </aside>
    </div>
  </section>
}
