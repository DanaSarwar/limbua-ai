import { formatDayFirst } from './format'
import { translate, type Language, type MessageKey } from './i18n'
import { diagnosticReasonKeys, displayAnswer } from './ReviewSources'
import type { PreparationIssue, Review, ReviewField, Source } from './types'

const copy = {
  en: { suggested: 'Suggested from Knowledge', open: 'Needs your answer.', why: 'Why', check: 'Check', knowledge: 'Knowledge has',
    more: 'more', validUntil: 'valid until', completion: 'date of this review', parts: 'part of the question is not confirmed by the sources.' },
  de: { suggested: 'Vorschlag aus Knowledge', open: 'Braucht Ihre Antwort.', why: 'Warum', check: 'Prüfen', knowledge: 'Knowledge hat',
    more: 'weitere', validUntil: 'gültig bis', completion: 'Datum dieser Prüfung', parts: 'ein Teil der Frage ist durch die Quellen nicht bestätigt.' },
}
const reasonKeys = new Set(['unknown_applicability', 'unsupported_control', 'no_safe_match', 'missing_provenance', 'not_written'])

/** The first sentence of an explanation: enough for the employee, the rest is in the trace. */
export function firstSentence(text: string): string {
  const end = text.search(/[.!?](\s|$)/)
  return end === -1 ? text : text.slice(0, end + 1)
}

/** "Muster Rösterei self-assessment, page 8 (+1 more)". */
function sourceText(sources: Source[], language: Language): string | null {
  const text = copy[language]
  const first = sources[0]
  if (!first) return null
  if (first.origin === 'run_context') return text.completion
  const where = [first.evidence_locator, first.valid_until && `${text.validUntil} ${formatDayFirst(first.valid_until)}`].filter(Boolean).join(', ')
  return `${first.title}${where ? `, ${where}` : ''}${sources.length > 1 ? ` (+${sources.length - 1} ${text.more})` : ''}`
}

/** The explanation of one diagnostic, if the interface knows it. */
function explanation(issue: PreparationIssue, language: Language): string | null {
  const key = issue.reason.startsWith('answer_requirement') ? 'compoundClaimUnproven' : diagnosticReasonKeys[issue.reason]
  return key ? translate(language, key) : null
}

/** The developer's trace: question number and every reason code, so a comment can be followed back. */
function traceLine(row: ReviewField, issues: PreparationIssue[]): string {
  const codes = [...new Set([...issues.map(issue => issue.reason), ...(row.reason ? [row.reason] : [])])]
  return `Ref: Q${row.field_index + 1}${codes.length ? ` · ${codes.join(' · ')}` : ''}`
}

/** The comment shown beside one question in the document: a short summary, then the trace. */
export function reviewNote(row: ReviewField, issues: PreparationIssue[], language: Language): string | null {
  const text = copy[language]
  const own = issues.filter(issue => issue.field_index === row.field_index)
  const unconfirmed = (row.requirements ?? []).some(item => item.status !== 'supported')
  if (row.status === 'proposed') {
    const source = sourceText(row.sources, language)
    const advice = own.filter(issue => issue.severity === 'advisory').map(issue => explanation(issue, language)).find(Boolean)
    return [source ? `${text.suggested}: ${source}.` : `${text.suggested}.`,
      advice ? `${text.check}: ${firstSentence(advice)}` : unconfirmed ? `${text.check}: ${text.parts}` : null,
      traceLine(row, own)].filter(Boolean).join('\n')
  }
  if (row.status === 'manual_review') {
    // The most specific reason wins: a diagnostic for this field, else the general reason.
    const specific = own.filter(issue => issue.severity !== 'advisory').map(issue => explanation(issue, language)).find(Boolean)
    const general = row.reason && reasonKeys.has(row.reason) ? translate(language, row.reason as MessageKey) : translate(language, 'defaultReason')
    const suggestion = row.review_suggestion
    const held = suggestion && `${text.knowledge}: ${suggestion.label} = ${displayAnswer(suggestion.value, language)}${suggestion.sources.length ? ` (${sourceText(suggestion.sources, language)})` : ''}`
    return [text.open, `${text.why}: ${firstSentence(specific ?? general)}`, held, traceLine(row, own)].filter(Boolean).join('\n')
  }
  // Existing answers and not-applicable questions are left as they are, without a comment.
  return null
}

/** Every comment for a review, by field index, as the editor draft expects them. */
export function reviewNotes(review: Review, language: Language): Record<number, string> {
  const notes: Record<number, string> = {}
  for (const row of review.fields) {
    const note = reviewNote(row, review.diagnostics ?? [], language)
    if (note) notes[row.field_index] = note
  }
  return notes
}

/** What the review needs from the employee, for the bar above the document. */
export function reviewCounts(review: Review) {
  return {
    suggested: review.fields.filter(row => row.status === 'proposed').length,
    open: review.fields.filter(row => row.status === 'manual_review').length,
  }
}
