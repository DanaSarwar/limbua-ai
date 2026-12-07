export type Choice = { id: string; label: string }
/** A setup choice suggested from the form, with the exact words that show it. */
export type SuggestedChoice = Choice & { quote: string }
export type SetupSuggestion = { respondent: SuggestedChoice | null; products: SuggestedChoice[]; issues: string[] }
export type PreparationProgress = {
  stage: 'preparing' | 'interpreting' | 'proposing' | 'correcting' | 'verifying' | 'validating' | 'review' | 'complete'
  activity: 'upload' | 'knowledge' | 'document' | 'rendering' | 'interpretation' | 'draft_inspection' | 'verification' | 'answers' | 'review'
  state: 'running' | 'complete' | 'failed' | 'canceled'
  elapsed_seconds: number
}
export type PreparationIssue = {
  stage: 'discovery' | 'interpretation' | 'knowledge' | 'applicability' | 'writing'
  reason: string
  field_index: number | null
  reference_ids: string[]
  severity?: 'blocking' | 'review' | 'advisory'
}
export type CoverageSummary = {
  identified_questions?: number
  unresolved_questions?: number
  candidate_locations: number
  mapped_questions: number
  proposed_questions: number
  manual_questions: number
  preserved_questions: number
  not_applicable_questions: number
  layout_locations: number
  unsupported_locations: number
  pending_locations: number
  failed_locations: number
}
export type ExcludedLocation = { target_id: string; location: string; nearby_text: string }
export type UnresolvedQuestion = { question_id: string; label: string; reasons: string[] }
export type Profile = Choice & { description?: string | null; roles: Record<string, string> }
export type Catalog = {
  default_profile: string
  default_respondent: string | null
  profiles: Profile[]
  entities: Choice[]
  sites: Choice[]
  products: Choice[]
  customers: Choice[]
  markets: Choice[]
  signers: Choice[]
  employee_roles?: Choice[]
}
export type ReviewStatus = 'proposed' | 'manual_review' | 'preserved' | 'not_applicable'
export type Source = {
  fact_id: string
  source_id: string
  title: string
  evidence_locator: string | null
  purpose: string
  valid_until: string | null
  review_due: string | null
  origin: string
}
export type ReviewField = {
  requirements?: { quote: string; status: 'supported' | 'contradicted' | 'unknown' | 'needs_review' }[]
  field_index: number
  label: string
  context_labels: string[]
  answer_type: string
  location: string
  status: ReviewStatus
  proposed_value: string | null
  selected_options: string[]
  sources: Source[]
  reason: string | null
  editable: boolean
  review_suggestion?: { label: string; value: string; fact_ids: string[]; sources: Source[] } | null
}
export type Review = {
  review_id: string
  filename: string
  processing_mode?: 'assisted'
  preparation_seconds?: number | null
  coverage_summary?: CoverageSummary | null
  excluded_locations?: ExcludedLocation[]
  unresolved_questions?: UnresolvedQuestion[]
  model_request_counts?: { propose: number; correct: number; verify: number; total: number } | null
  image_pages_submitted?: number
  model_request_statistics?: { stage: 'propose' | 'correct' | 'verify'; elapsed_seconds: number;
    first_content_seconds: number | null; response_characters: number; complete: boolean; request_characters?: number;
    draft_questions?: number | null; draft_proposals?: number | null;
    parsed_fields?: number | null; parsed_edits?: number | null; accepted_edits?: number | null;
    kept_fields?: number | null }[]
  diagnostics?: PreparationIssue[]
  profile_id: string
  signer_id: string | null
  as_of: string
  completion_date: string
  context_roles: { role: string; kind: string; id: string }[]
  fields: ReviewField[]
  attachments: AttachmentTask[]
  exported: boolean
  contact_selections?: Record<string, string>
  contacts?: { role: string; name: string | null; email: string | null; phone: string | null }[]
}
export type AttachmentTask = {
  task_id: string
  instruction: string
  location: string
  field_index: number | null
  context: string | null
  conditional: boolean
  status: 'missing' | 'supplied' | 'unresolved' | 'not_applicable'
  filename: string | null
  files?: { file_id: string; filename: string; source_id: string | null }[]
}
export type ExistingAttachmentFile = {
  source_id: string
  title: string
  filename: string
  valid_until: string | null
  notes: string | null
  source_url: string
  matches_request: boolean
  available: boolean
  problem: string | null
}
export type Decision = 'accept' | 'skip' | 'edit'
export type ExportResult = {
  review_id: string
  filled_count: number | null
  edited_count: number | null
  manual_review_count: number | null
  download_url: string
  bundle_url: string | null
  attachments_supplied: number
  attachments_unresolved: number
  attachments_not_applicable: number
  document_reviewed?: boolean
}

/** One change the employee made, as learning reads it (learning/session.py plan_json). */
export type LearningItem = {
  id: string; question: string; engine_answer: string; employee_answer: string
  change: 'new' | 'changed'; outcome: 'save' | 'known' | 'not_learned' | 'refused'
  summary: string; reason: string; replaces: string | null; new_meaning: string | null
  /** Kept suggestions (learning/store.py): still to decide, saved to Knowledge, or kept for that form only. */
  status: 'open' | 'saved' | 'only_here'
}
/** One open suggestion in Knowledge → To review, with the questionnaire it came from. */
export type LearningSuggestion = LearningItem & {
  batch_id: string; questionnaire: string; read_at: string
  /** "holder": another colleague for a responsibility; it cannot be changed, only saved or kept for that form. */
  kind: 'answer' | 'holder'
  /** Other questionnaires where the employee made the same change; saving one decides them all. */
  repeats: { batch_id: string; id: string; questionnaire: string }[]
}
/** Another holder written into a contact row: filled first from now on (holds) or proposed as a new holder. */
export type HolderSwitch = { id: string; role: string; previous: string; person: string; holds: boolean; summary: string; status: 'open' | 'saved' | 'only_here' }
export type LearningPlan = { items: LearningItem[]; unchanged: number; never_learned: number; waiting: number; issues: string[]
  switches: HolderSwitch[]; /** Saved automatically right after this reading. */ switched?: HolderSwitch[]
  /** Why a note did not become a suggestion (for example: the value is not written in it). */ note_messages?: string[] }
