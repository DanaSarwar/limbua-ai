import { formatDayFirst } from './format'
import { translate, type Language, type MessageKey } from './i18n'
import type { PreparationIssue, Source, ReviewField } from './types'

const reasonKeys = new Set<MessageKey>(['unknown_applicability', 'unsupported_control', 'no_safe_match', 'missing_provenance', 'not_written'])

export const diagnosticReasonKeys: Record<string, MessageKey> = {
  ambiguous_status_components: 'ambiguousStatusReview',
  target_decision_conflicts_with_question: 'targetConflictReview',
  uncertain_mapping_or_answer: 'uncertainProposal',
  named_certificate_answer_conflict: 'certificateProposalMismatch',
  choice_requires_one_boolean_answer: 'booleanProposalMismatch',
  choice_requires_boolean_answer: 'booleanProposalMismatch',
  condition_unresolved: 'conditionalProposalUnresolved',
  requested_topic_answer_conflict: 'topicCategoryAdvice',
  literal_topic_category_difference: 'topicCategoryAdvice',
  requested_subject_role_answer_conflict: 'subjectProposalMismatch',
  requested_subject_role_unavailable: 'contactUnavailable',
  condition_requested_subject_role_answer_conflict: 'subjectProposalMismatch',
  condition_requested_subject_role_unavailable: 'contactUnavailable',
  condition_knowledge_not_eligible: 'ineligibleProposal',
  knowledge_reference_not_eligible: 'ineligibleProposal',
  portfolio_does_not_establish_delivered_products: 'deliveryScopeMismatch',
  named_negative_does_not_establish_general_status: 'generalCertificateUnproven',
  indistinguishable_choice_questions: 'ambiguousChoiceQuestions',
  regularity_does_not_establish_frequency: 'frequencyUnproven',
  native_contact_responsibility_answer_conflict: 'contactScopeMismatch',
  contact_detail_apart_from_contact: 'contactDetailApart',
  requested_contact_role_unavailable: 'contactUnavailable',
  requested_contact_detail_unavailable: 'contactUnavailable',
  certificate_status_not_established: 'certificateStatusUnproven',
  specifications_do_not_establish_inspections: 'inspectionUnproven',
  adjacent_answer_area_observed: 'adjacentAreaAdvice',
  label_inside_response_grid: 'responseGridReview',
  response_grid_target_mismatch: 'responseGridTargetReview',
  requested_website_but_other_value: 'websiteValueReview',
  literal_claim_qualifier_conflict: 'claimEvidenceConflict',
  compound_claim_evidence_incomplete: 'compoundClaimUnproven',
  physical_site_address_not_established: 'physicalSiteAddressUnproven',
  requested_detail_kind_conflict: 'answerDetailMismatch',
  native_column_citation_conflict: 'answerDetailMismatch',
  requested_phone_but_other_value: 'answerDetailMismatch',
  requested_email_but_other_value: 'answerDetailMismatch',
  literal_procedure_claim_conflict: 'claimEvidenceConflict',
  checking_does_not_establish_operation: 'claimEvidenceConflict',
  requested_list_detail_not_established: 'listEvidenceReview',
  negative_statement_polarity_needs_review: 'booleanPolarityReview',
  alternative_activity_needs_detail: 'alternativeActivityReview',
  qualified_certificate_identity_unresolved: 'qualifiedCertificateReview',
  company_overview_does_not_establish_site_products: 'siteProductsReview',
  agent_verification_missing: 'agentUnverified',
  agent_verification_not_run: 'agentNotChecked',
  agent_requirement_not_verified: 'agentUnverified',
  agent_verification_uncertain: 'agentUnverified',
  agent_verification_duplicate: 'agentUnverified',
  agent_verification_reference_conflict: 'agentUnverified',
  agent_location_not_verified: 'agentLocationReview',
  agent_group_not_verified: 'agentLocationReview',
  agent_evidence_not_supported: 'agentEvidenceRejected',
  agent_draft_mismatch: 'agentDraftMismatch',
  adjacent_unsupported_area_observed: 'adjacentUnsupportedReview',
  question_target_location_mismatch: 'distantLocationAdvice',
  question_target_row_mismatch: 'rowAssociationReview',
  native_condition_assumption: 'conditionInterpretationReview',
  low_interpretation_confidence: 'uncertainProposal',
  question_uses_response_labels: 'questionCitationReview',
  nearby_existing_choice_unmapped: 'existingChoiceReview',
  header_choice_group_needs_review: 'choiceGroupReview',
}

export function displayReason(reason: string | null, language: Language, issues: PreparationIssue[] = []): string {
  const summary = reason ? reasonKeys.has(reason as MessageKey) ? translate(language, reason as MessageKey) : reason.replaceAll('_', ' ') : translate(language, 'defaultReason')
  const explanations = [...new Set(issues.flatMap(issue => {
    const key = issue.reason.startsWith('answer_requirement') ? 'compoundClaimUnproven' : diagnosticReasonKeys[issue.reason]
    return key ? [translate(language, key)] : []
  }))]
  return [summary, ...explanations].join(' ')
}

export function displayAnswer(value: string | null | undefined, language: Language): string {
  if (value === 'Yes' || value === 'No') return translate(language, value === 'Yes' ? 'yes' : 'no')
  return value ?? ''
}

export function RequiredParts({ requirements = [], language }: {
  requirements?: ReviewField['requirements']; language: Language
}) {
  if (!requirements.length) return null
  const de = language === 'de'
  const labels = {
    supported: de ? 'Durch Belege bestätigt' : 'Confirmed by evidence',
    contradicted: de ? 'Durch Belege widerlegt' : 'Contradicted by evidence',
    unknown: de ? 'Kein nutzbarer Beleg ausgewählt' : 'No usable evidence selected',
    needs_review: de ? 'Muss geprüft werden' : 'Needs review',
  }
  return <div className="manual-note"><strong>{de ? 'Gefragte Bestandteile' : 'Required parts'}</strong>
    <ul>{requirements.map((item,index) => <li key={index}><p>{item.quote}</p><span>{labels[item.status]}</span></li>)}</ul>
  </div>
}

export function GuardNotes({ issues = [], language }: { issues?: PreparationIssue[]; language: Language }) {
  const de = language === 'de'
  const advice = issues.filter(issue => issue.severity === 'advisory')
  if (!advice.length) return null
  return <div className="manual-note" role="note"><strong>{de ? 'Hinweis zur Prüfung' : 'Review advice'}</strong>
    {[...new Set(advice.map(issue => diagnosticReasonKeys[issue.reason]
      ? translate(language, diagnosticReasonKeys[issue.reason]) : issue.reason.replaceAll('_', ' ')))].map(message => <p key={message}>{message}</p>)}
  </div>
}

export function UnappliedSuggestion({ suggestion, language, onKnowledge }: {
  suggestion: ReviewField['review_suggestion']; language: Language; onKnowledge?: (key: string) => void
}) {
  if (!suggestion) return null
  const de = language === 'de'
  return <div className="manual-note">
    <strong>{de ? 'Zurückgehaltener Quellenwert' : 'Withheld source value'}</strong>
    <p>{de ? 'Dieser Wert wurde nicht eingetragen. Bedeutung, Zuordnung und Bedingungen zuerst prüfen. Er kann nicht als Vorschlag übernommen werden.'
      : 'This value has not been inserted. Check the meaning, location and conditions first. It cannot be accepted as an approved proposal.'}</p>
    <p>{suggestion.label}</p><div className="proposed-answer">{displayAnswer(suggestion.value, language)}</div>
    <ReviewSources sources={suggestion.sources} language={language} onKnowledge={onKnowledge} />
  </div>
}

export default function ReviewSources({ sources, language, onKnowledge }: {
  sources: Source[]; language: Language; onKnowledge?: (key: string) => void
}) {
  const t = (key: MessageKey) => translate(language, key)
  return sources.length ? <>{sources.map((source, index) => <div className="source-card" key={`${source.fact_id}-${source.source_id}-${index}`}>
    <strong>{source.title}</strong>
    {source.origin === 'run_context' ? <p>{t('completionSource')}</p> : <>
      {source.evidence_locator && <p>{t('location')}: {source.evidence_locator}</p>}
      {source.valid_until && <p>{t('validUntil')}: {formatDayFirst(source.valid_until)}</p>}
      {source.review_due && <p>{t('reviewDue')}: {formatDayFirst(source.review_due)}</p>}
      {onKnowledge && <button className="text-button source-knowledge-link" onClick={() => onKnowledge(`facts.${source.fact_id}`)}>{language === 'de' ? 'In Knowledge ansehen' : 'View in Knowledge'} ↗</button>}
    </>}
  </div>)}</> : <p className="muted">{t('noSources')}</p>
}
