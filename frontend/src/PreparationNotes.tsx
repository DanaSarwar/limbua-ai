import type { Language } from './i18n'
import type { PreparationIssue, CoverageSummary, ExcludedLocation, UnresolvedQuestion } from './types'
import { formatDuration, reviewLocation } from './format'
import './processing.css'

const incompleteReasons = new Set(['discovery_deadline_exhausted', 'model_went_quiet', 'discovery_request_failed', 'model_refused_discovery',
  'incomplete_model_response', 'invalid_interpretation_response', 'empty_model_response', 'invalid_model_envelope',
  'model_response_exceeds_limit', 'interpretation_item_budget_exhausted',
  'no_questions_interpreted', 'agent_proposal_incomplete', 'agent_verification_failed', 'agent_verification_invalid',
  'agent_verification_deadline_exhausted', 'agent_draft_unavailable', 'agent_correction_incomplete',
  'single_request_document_exceeds_limit', 'single_request_context_exceeds_limit', 'excluded_native_targets'])

export function preparationIncomplete(issues: PreparationIssue[]): boolean {
  return issues.some(issue => incompleteReasons.has(issue.reason) || /^model_http_[1-5]\d\d$/.test(issue.reason))
}

/** True when the review should warn that preparation did not read or check everything. */
export function preparationNeedsAttention({ issues = [], coverage, excludedLocations = [], unresolvedQuestions = [] }: {
  issues?: PreparationIssue[]; coverage?: CoverageSummary | null; excludedLocations?: ExcludedLocation[]; unresolvedQuestions?: UnresolvedQuestion[]
}): boolean {
  const capacityExceeded = issues.some(issue => ['single_request_document_exceeds_limit', 'single_request_context_exceeds_limit'].includes(issue.reason))
  const excluded = Math.max(excludedLocations.length, coverage?.layout_locations ?? 0) > 0 || issues.some(issue => issue.reason === 'excluded_native_targets')
  const noQuestions = issues.some(issue => issue.reason === 'no_questions_interpreted')
  return capacityExceeded || excluded || unresolvedQuestions.length > 0 || (coverage ? coverage.pending_locations > 0 || noQuestions
    || issues.some(issue => issue.reason === 'answer_not_processed') : preparationIncomplete(issues))
}

export default function PreparationNotes({ issues = [], seconds, requestCount, coverage, excludedLocations = [], unresolvedQuestions = [], language }: {
  issues?: PreparationIssue[]; seconds?: number | null; requestCount?: number; coverage?: CoverageSummary | null; excludedLocations?: ExcludedLocation[]; unresolvedQuestions?: UnresolvedQuestion[]; language: Language
}) {
  const de = language === 'de'
  const noQuestions = issues.some(issue => issue.reason === 'no_questions_interpreted')
  const providerFailure = issues.some(issue => issue.reason === 'discovery_request_failed' || /^model_http_[1-5]\d\d$/.test(issue.reason))
  const imagesUnavailable = issues.some(issue => issue.reason.startsWith('document_images_'))
  const capacityExceeded = issues.some(issue => ['single_request_document_exceeds_limit',
    'single_request_context_exceeds_limit'].includes(issue.reason))
  const correctionIncomplete = issues.some(issue => issue.reason === 'agent_correction_incomplete')
  const proposalIncomplete = issues.some(issue => issue.reason === 'agent_proposal_incomplete')
  const unverified = issues.some(issue => issue.reason.startsWith('agent_verification')
    || ['agent_evidence_not_supported', 'agent_location_not_verified', 'agent_group_not_verified', 'agent_draft_mismatch', 'agent_requirement_not_verified'].includes(issue.reason))
  const excludedCount = Math.max(excludedLocations.length, coverage?.layout_locations ?? 0)
  const hasExcluded = excludedCount > 0 || issues.some(issue => issue.reason === 'excluded_native_targets')
  const incomplete = preparationNeedsAttention({ issues, coverage, excludedLocations, unresolvedQuestions })
  const interrupted = incomplete && issues.some(issue => preparationIncomplete([issue])
    && issue.reason !== 'no_questions_interpreted' && issue.reason !== 'excluded_native_targets')
  const failed = interrupted && !(coverage?.identified_questions ?? coverage?.mapped_questions)
  const stages = [
    ['discovery', de ? 'Dokument lesen' : 'Document reading', de ? 'Nicht zugeordnete Stellen sind keine vollständig geprüften Fragen. Weitere Leerfelder im Dokument prüfen.' : 'Unassessed locations are not fully checked questions. Check the other blanks in the document.'],
    ['interpretation', de ? 'Fragen und Antwortstellen' : 'Questions and response locations', de ? 'Markierte Zuordnungen und Bedeutungen prüfen.' : 'Review the flagged question-to-answer associations and meanings.'],
    ['knowledge', de ? 'Antwortvorschläge' : 'Answer proposals', de ? 'Für einige Fragen liegt kein nutzbarer Vorschlag vor. Das bedeutet nicht, dass die Information im Firmenwissen fehlt.' : 'Some questions have no usable proposal. This does not establish that company knowledge lacks the answer.'],
    ['applicability', de ? 'Bedingungen' : 'Document conditions', de ? 'Bedingte Fragen und nicht zutreffende Abschnitte prüfen.' : 'Check conditional questions and sections that do not apply.'],
    ['writing', de ? 'Dokumentaufbau' : 'Document layout', de ? 'Nicht unterstützte Bereiche und Steuerelemente müssen manuell ausgefüllt werden.' : 'Unsupported regions and controls need manual completion.'],
  ] as const
  const pendingCount = coverage?.pending_locations ?? 0
  const duration = typeof seconds === 'number' && Number.isFinite(seconds) ? <>{interrupted
    ? de ? 'Versuch beendet nach' : 'Attempt ended after'
    : de ? 'Vorbereitet in' : 'Prepared in'} <strong>{formatDuration(seconds, language)}</strong></> : null
  // The reviewer sees one warning and the lists to inspect; technical explanations stay one click away.
  return <section className="preparation-notes" aria-label={de ? 'Vorbereitung' : 'Preparation'}>
    {incomplete && <p className="preparation-incomplete" role="alert">{failed
      ? de ? 'Die KI-Analyse ist fehlgeschlagen. Ein nutzbares Ergebnis der Fragenerkennung liegt nicht vor. Starten Sie die Vorbereitung später erneut.' : 'AI analysis failed. No usable question-recognition result is available. You can prepare the questionnaire again later.'
      : noQuestions
      ? de ? 'Die KI hat in mindestens einem Abschnitt keine Antwortfelder zugeordnet. Diese Abschnitte sind noch nicht ausgefüllt und müssen im Dokument geprüft werden.' : 'AI did not map any answer fields in one or more sections. Those sections are still unfilled and need review in the document.'
      : de ? `Die KI-Vorbereitung ist unvollständig.${pendingCount ? ` ${pendingCount} mögliche Antwortstellen wurden nicht geprüft.` : ''} Bitte die übrigen Abschnitte im Dokument prüfen und ausfüllen.`
        : `AI preparation is incomplete.${pendingCount ? ` ${pendingCount} possible answer locations were not assessed.` : ''} Check and complete the remaining sections in the document.`}</p>}
    {unresolvedQuestions.length > 0 && <details className="excluded-locations" open>
      <summary>{de ? 'Mögliche Fragen mit ungeklärter Antwortstelle' : 'Question candidates with unresolved answer locations'} ({unresolvedQuestions.length})</summary>
      <p>{de
        ? 'Die KI hat diese möglichen Fragen erkannt, konnte ihre Antwortstellen oder Auswahlfelder jedoch nicht sicher zuordnen. Es wurden keine Werte eingetragen. Bitte diese Stellen im Dokument prüfen und echte Fragen manuell ausfüllen.'
        : 'AI identified these possible questions but could not safely map their answer areas or choices. No values were written. Check these locations in the document and complete real questions manually.'}</p>
      <ul>{unresolvedQuestions.map(question => <li key={question.question_id}><span>{question.label}</span></li>)}</ul>
    </details>}
    {hasExcluded && <details className="excluded-locations" open><summary>{de ? 'Von der KI ausgelassene Stellen' : 'Locations excluded by AI'}{excludedCount > 0 && ` (${excludedCount})`}</summary>
      <p>{de
        ? 'Die KI hat diese Stellen als „keine Frage“ eingestuft. Sie fehlen in der Fragenliste. Bitte im Dokument prüfen; darunter können echte Antwortfelder sein.'
        : 'AI marked these locations as “not a question”, so they are absent from the question list. Check them in the document; they may include real answer blanks.'}</p>
      {excludedLocations.length > 0 && <ul>{excludedLocations.map(location => <li key={location.target_id}>
        <strong>{reviewLocation(location.location, language)}</strong>
        <span>{location.nearby_text || (de ? 'Leere Stelle ohne benachbarten Text.' : 'Blank location without nearby text.')}</span>
      </li>)}</ul>}
    </details>}
    <details className="run-details"><summary>{duration ?? (de ? 'Vorbereitung' : 'Preparation')}<span className="run-details-more">{de ? 'Details' : 'Details'}</span></summary><div className="run-details-body">
    {typeof requestCount === 'number' && <p>{de ? 'KI-Anfragen' : 'AI requests'}: <strong>{requestCount}</strong></p>}
    {capacityExceeded && <p>{de
      ? 'Die Kapazität der KI-Verbindung reicht für das vollständige Dokument mit Firmenwissen und Prüfung nicht aus. Der Durchlauf ist unvollständig. Nicht abschließend bestätigte Antworten bleiben leer; dies bedeutet nicht, dass die Antworten im Firmenwissen fehlen.'
      : 'The AI connection cannot hold the complete document, company knowledge and review together. This run is incomplete. Answers without a completed final check stay blank; this does not mean the answers are missing from company knowledge.'}</p>}
    {proposalIncomplete && <p>{de
      ? 'Der erste KI-Durchlauf wurde nicht abgeschlossen. Spätere Schritte garantieren keine vollständige Prüfung; bitte die noch ungeprüften Stellen beachten.'
      : 'The first AI pass did not finish. Later steps do not guarantee full coverage; check the remaining unassessed locations.'}</p>}
    {correctionIncomplete && <p>{de
      ? 'Die Entwurfskorrektur konnte nicht abgeschlossen werden. Nur abschließend bestätigte Vorschläge werden angeboten.'
      : 'Draft correction could not finish. Only proposals confirmed by the final check are offered.'}</p>}
    {unverified && <p>{de
      ? 'Die abschließende Prüfung hat nicht alle Vorschläge bestätigt. Nicht bestätigte Antworten bleiben leer und müssen manuell geprüft werden.'
      : 'The final check did not confirm all proposals. Unconfirmed answers stay blank and need manual review.'}</p>}
    {imagesUnavailable && <p>{de
      ? 'Die KI konnte keine Seitenbilder verwenden. Unklare Stellen und fehlende Antworten bitte im Originaldokument prüfen.'
      : 'Page pictures were unavailable to the AI. Check unclear locations and missing answers in the original document.'}</p>}
    {providerFailure && incomplete && !failed && <p>{de
      ? 'Der KI-Dienst konnte einige Anfragen nicht abschließen. Die betroffenen Abschnitte sind unvollständig; das bedeutet nicht, dass Antworten im Firmenwissen fehlen.'
      : 'The AI service could not complete some requests. Those sections are incomplete; this does not mean the answers are missing from company knowledge.'}</p>}
    {coverage && <div className="preparation-coverage">
      {!failed && <p><strong>{coverage.identified_questions ?? coverage.mapped_questions} {coverage.identified_questions == null ? de ? 'Fragen zugeordnet' : 'questions mapped' : de ? 'mögliche Fragen erkannt' : 'question candidates identified'}</strong> · {coverage.proposed_questions} {de ? 'Vorschläge' : 'suggestions'} · {coverage.manual_questions} {de ? 'manuell zu prüfen' : 'need manual review'}</p>}
      {coverage.pending_locations > 0 && <p>{de
        ? `${coverage.pending_locations} weitere mögliche Antwortstellen sind noch nicht zugeordnet. Diese Leerstellen im Dokument prüfen.`
        : `${coverage.pending_locations} other possible answer locations remain unassessed. Check those blanks in the document.`}</p>}
      {coverage.unsupported_locations > 0 && <p>{coverage.unsupported_locations} {de ? 'Antwortstellen benötigen manuelle Bearbeitung im Dokument.' : 'locations require manual completion in the document.'}</p>}
    </div>}
    {issues.length > 0 && <><p className="run-details-heading">{de ? 'Hinweise zur Vorbereitung' : 'Preparation notes'} ({issues.length})</p><ul>{stages.map(([stage, title, help]) => {
      const findings = issues.filter(issue => issue.stage === stage)
      const reviews = findings.filter(issue => issue.severity === 'review').length
      const advice = findings.filter(issue => issue.severity === 'advisory').length
      return findings.length ? <li key={stage}><strong>{title} · {findings.length} {de ? 'Hinweise' : 'notes'}</strong><span>{help}</span>
        {(reviews > 0 || advice > 0) && <span>{de ? 'Auslegungen zu prüfen' : 'Interpretations to review'}: {reviews} · {de ? 'Unverbindliche Hinweise' : 'Advisory notes'}: {advice}</span>}</li> : null
    })}</ul></>}
    </div></details>
  </section>
}
