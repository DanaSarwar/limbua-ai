import type { Catalog, ExistingAttachmentFile, Decision, ExportResult, LearningPlan, LearningSuggestion, Review, PreparationProgress, SetupSuggestion } from './types'
import type { KnowledgeSnapshot } from './knowledge/model'
import type { EditorIdentity, ChangePreview, ChangeRequest, HistorySnapshot } from './admin/model'

const preparationErrors = ['aiUnavailable', 'aiTimedOut', 'aiInvalidResponse', 'aiCapacityExceeded',
  'aiKeyMissing'] as const

export class PreparationError extends Error {
  readonly messageKey: typeof preparationErrors[number]

  constructor(message: string, messageKey: typeof preparationErrors[number]) {
    super(message)
    this.messageKey = messageKey
  }
}

async function localFetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  try {
    return await fetch(input, init)
  } catch {
    if (init?.signal?.aborted) throw new DOMException('Preparation canceled.', 'AbortError')
    throw new Error('Cannot reach the local Limbua AI server. Start or restart it with `python run_web.py`, then reload this page.')
  }
}

async function result<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    const message = typeof body?.detail === 'string' ? body.detail : `Request failed (${response.status}).`
    const key = preparationErrors.find(key => key === response.headers.get('X-Limbua-Preparation-Error'))
    if (key) throw new PreparationError(message, key)
    throw new Error(message)
  }
  return response.json() as Promise<T>
}

export async function getCatalog(): Promise<Catalog> {
  return result(await localFetch('/api/catalog'))
}

export async function getKnowledge(): Promise<KnowledgeSnapshot> {
  const snapshot = await result<KnowledgeSnapshot>(await localFetch('/api/knowledge', { cache: 'no-store' }))
  if (!Array.isArray(snapshot.entries) || !Array.isArray(snapshot.categories) || !snapshot.fact_owners) {
    throw new Error('Restart Limbua AI to load the updated Knowledge browser.')
  }
  return snapshot
}

export async function getHealth(): Promise<{ model_key_configured: boolean; model_key_required?: boolean; review_editing?: boolean; reviewer_name_optional?: boolean; knowledge_saving?: boolean; knowledge_history?: boolean; document_editor?: boolean; prototype_demo?: boolean; assisted_processing?: boolean; assisted_workflow?: 'three_step_document_agent'; preparation_progress?: boolean }> {
  return result(await localFetch('/api/health'))
}

/** Opens (or reopens) the editable draft. `notes` become comments beside each answer in the
 *  temporary draft; the server uses them only the first time and removes them on export. */
export async function openDocumentEditor(reviewId: string, notes: Record<number, string> = {}): Promise<{ script_url: string; config: Record<string, unknown> }> {
  return result(await localFetch(`/api/reviews/${reviewId}/editor`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ notes }) }))
}

export async function prepareEditorExample(suffix: 'docx' | 'xlsx', signal?: AbortSignal): Promise<Review> {
  const started = performance.now()
  const review = await result<Review>(await localFetch(`/api/editor-demo/reviews/${suffix}`, { method: 'POST', signal }))
  return { ...review, preparation_seconds: review.preparation_seconds ?? (performance.now() - started) / 1000 }
}

export async function saveEditorDocument(reviewId: string, expectChanges: boolean): Promise<{ requested_revision: string }> {
  return result(await localFetch(`/api/reviews/${reviewId}/editor/save`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ expect_changes: expectChanges }),
  }))
}

export async function editorSaveStatus(reviewId: string): Promise<{ pending: boolean; saved_revision: string | null; error: string | null }> {
  return result(await localFetch(`/api/reviews/${reviewId}/editor/save-status`, { cache: 'no-store' }))
}

export async function exportEditedDocument(reviewId: string, revision: string): Promise<ExportResult> {
  return result(await localFetch(`/api/reviews/${reviewId}/export-document`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ saved_revision: revision, approved: true }),
  }))
}

async function editPost<T>(path: string, body: object, session: EditorIdentity): Promise<T> {
  return result(await localFetch(path, { method: 'POST', headers: {
    'Content-Type': 'application/json', 'X-Limbua-Editor': encodeURIComponent(session.name),
  }, body: JSON.stringify(body) }))
}

export async function previewKnowledgeChange(request: ChangeRequest, session: EditorIdentity): Promise<ChangePreview> {
  return editPost('/api/knowledge/changes/preview', request, session)
}
export async function saveKnowledgeChange(request: ChangeRequest, session: EditorIdentity): Promise<{ revision: string }> {
  return editPost('/api/knowledge/changes', request, session)
}
export async function previewEmployeeArchive(entryKey: string, revision: string, reason: string, session: EditorIdentity): Promise<ChangePreview & { request: ChangeRequest }> {
  return editPost('/api/knowledge/employees/archive/preview', { entry_key: entryKey, expected_revision: revision, reason }, session)
}
export async function getKnowledgeHistory(): Promise<HistorySnapshot> {
  return result(await localFetch('/api/history/knowledge', { cache: 'no-store' }))
}
export async function previewRestoration(eventId: string, revision: string, reason: string, approved: boolean, session: EditorIdentity): Promise<ChangePreview> {
  return editPost(`/api/history/knowledge/${eventId}/restore/preview`, { expected_revision: revision, reason, approved_for_reuse: approved }, session)
}
export async function restoreKnowledge(eventId: string, revision: string, reason: string, approved: boolean, session: EditorIdentity, confirmedDeletion = false): Promise<{ revision: string }> {
  return editPost(`/api/history/knowledge/${eventId}/restore`, { expected_revision: revision, reason, approved_for_reuse: approved, confirmed_deletion: confirmedDeletion }, session)
}
export async function previewEmployee(request: object, session: EditorIdentity): Promise<ChangePreview & { request: ChangeRequest }> {
  return editPost('/api/knowledge/employees/preview', request, session)
}
export async function previewRecordDeletion(collection: string, identifier: string, revision: string, reason: string, session: EditorIdentity): Promise<ChangePreview & { request: ChangeRequest }> {
  return editPost('/api/knowledge/records/delete/preview', { collection, identifier, expected_revision: revision, reason }, session)
}
export async function deleteHistoryEntry(eventId: string, historyRevision: string, session: EditorIdentity): Promise<{ message: string }> {
  return editPost(`/api/history/knowledge/${eventId}/delete`, { expected_history_revision: historyRevision, confirmed: true }, session)
}

function observePreparation(id: string, onProgress: (progress: PreparationProgress) => void, signal?: AbortSignal): () => void {
  const controller = new AbortController()
  let timer: ReturnType<typeof setTimeout> | undefined
  let stopped = false
  const stop = () => {
    stopped = true
    clearTimeout(timer)
    controller.abort()
    signal?.removeEventListener('abort', stop)
  }
  const poll = async () => {
    try {
      const response = await localFetch(`/api/preparations/${id}`, { cache: 'no-store', signal: controller.signal })
      if (response.ok) {
        const progress = await response.json() as PreparationProgress
        if (!stopped) onProgress(progress)
      }
    } catch {
      // A missing status or interrupted poll must not fail the actual upload.
    }
    if (!stopped) timer = setTimeout(() => void poll(), 1000)
  }
  if (signal?.aborted) stop()
  else {
    signal?.addEventListener('abort', stop, { once: true })
    timer = setTimeout(() => void poll(), 250)
  }
  return stop
}

export async function prepareReview(file: File, options: {
  product_id?: string | null; additional_product_ids?: string[]; respondent_id?: string | null
  signer_id?: string | null
}, signal?: AbortSignal,
  onProgress?: (progress: PreparationProgress) => void): Promise<Review> {
  const form = new FormData()
  form.append('file', file)
  form.append('options', JSON.stringify(options))
  const started = performance.now()
  const id = onProgress ? crypto.randomUUID() : null
  const headers: Record<string, string> = {}
  if (id) headers['X-Limbua-Preparation-ID'] = id
  const stop = id && onProgress ? observePreparation(id, onProgress, signal) : () => {}
  try {
    const review = await result<Review>(await localFetch('/api/reviews', {
      method: 'POST', body: form, signal,
      ...(Object.keys(headers).length ? { headers } : {}),
    }))
    return { ...review, preparation_seconds: review.preparation_seconds ?? (performance.now() - started) / 1000 }
  } finally { stop() }
}

/** Ask the server which company and products the form itself points to; the employee confirms. */
export async function suggestSetup(file: File, signal?: AbortSignal): Promise<SetupSuggestion> {
  const form = new FormData()
  form.append('file', file)
  return result<SetupSuggestion>(await localFetch('/api/setup-suggestion', { method: 'POST', body: form, signal }))
}

export async function exportReview(
  reviewId: string,
  decisions: Record<number, Decision>,
  editedValues: Record<number, string>,
): Promise<ExportResult> {
  return result(await localFetch(`/api/reviews/${reviewId}/export`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ decisions, edited_values: editedValues }),
  }))
}

export async function supplyAttachment(reviewId: string, taskId: string, file: File): Promise<Review> {
  const form = new FormData()
  form.append('file', file)
  return result(await localFetch(`/api/reviews/${reviewId}/attachments/${taskId}/file`, { method: 'POST', body: form }))
}

export async function getExistingAttachments(reviewId: string, taskId: string): Promise<ExistingAttachmentFile[]> {
  const response = await localFetch(`/api/reviews/${reviewId}/attachments/${taskId}/existing`, { cache: 'no-store' })
  if (response.status === 404) throw new Error('Restart Limbua AI to load the saved supporting-file library, then start a new review.')
  return result(response)
}

export async function addExistingAttachment(reviewId: string, taskId: string, sourceId: string): Promise<Review> {
  return result(await localFetch(`/api/reviews/${reviewId}/attachments/${taskId}/existing`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ source_id: sourceId }),
  }))
}

export async function removeAttachmentFile(reviewId: string, taskId: string, fileId: string): Promise<Review> {
  return result(await localFetch(`/api/reviews/${reviewId}/attachments/${taskId}/files/${fileId}/remove`, { method: 'POST' }))
}

export async function leaveAttachmentUnresolved(reviewId: string, taskId: string): Promise<Review> {
  return result(await localFetch(`/api/reviews/${reviewId}/attachments/${taskId}/unresolved`, { method: 'POST' }))
}

export async function skipRemainingAttachments(reviewId: string): Promise<Review> {
  return result(await localFetch(`/api/reviews/${reviewId}/attachments/skip-remaining`, { method: 'POST' }))
}

export async function markAttachmentNotApplicable(reviewId: string, taskId: string): Promise<Review> {
  return result(await localFetch(`/api/reviews/${reviewId}/attachments/${taskId}/not-applicable`, { method: 'POST' }))
}

/** The suggestions already read from this export (kept on the server), or null when none were read yet. */
export async function loadLearning(reviewId: string): Promise<LearningPlan | null> {
  const response = await localFetch(`/api/reviews/${reviewId}/learning`)
  if (response.status === 404) return null
  return result(response)
}

/** Read what the employee changed and propose what to learn. Keeps the suggestions; saves nothing to Knowledge. */
export async function proposeLearning(reviewId: string, notes: Record<string, string>, session: EditorIdentity): Promise<LearningPlan> {
  // The editor's name goes into History when another holder is saved as "used last" right away.
  const headers: Record<string, string> = { 'Content-Type': 'application/json', 'X-Limbua-Editor': encodeURIComponent(session.name) }
  return result(await localFetch(`/api/reviews/${reviewId}/learning`, {
    method: 'POST', headers, body: JSON.stringify({ notes }),
  }))
}

/** A note to Knowledge from To review: its lasting facts become suggestions there; nothing is saved. */
export async function sendKnowledgeNote(text: string, session: EditorIdentity): Promise<{ suggested: number; messages: string[] }> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json', 'X-Limbua-Editor': encodeURIComponent(session.name) }
  return result(await localFetch('/api/learning/notes', { method: 'POST', headers, body: JSON.stringify({ text }) }))
}

/** Every open learning suggestion of every exported questionnaire, checked against today's Knowledge. */
export async function loadLearningSuggestions(): Promise<LearningSuggestion[]> {
  return (await result<{ items: LearningSuggestion[] }>(await localFetch('/api/learning'))).items
}

const suggestionPath = (item: { batch_id: string; id: string }) =>
  `/api/learning/${encodeURIComponent(item.batch_id)}/${encodeURIComponent(item.id)}`

/** What saving would do with the employee's corrected answer ("Change"); saves nothing. */
export async function previewLearningSuggestion(item: LearningSuggestion, answer: string): Promise<LearningSuggestion> {
  return result(await localFetch(`${suggestionPath(item)}/preview`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ answer }),
  }))
}

/** Save one suggestion for all future questionnaires (one History entry); only called after the confirmation step. */
export async function saveLearningSuggestion(item: LearningSuggestion, answer: string | null, session: EditorIdentity): Promise<{ event_id: string | null }> {
  return editPost(`${suggestionPath(item)}/save`, { confirmed: true, answer }, session)
}

/** Keep the answer for its questionnaire only: nothing is saved to Knowledge. */
export async function keepLearningSuggestionHere(item: LearningSuggestion, session: EditorIdentity): Promise<void> {
  await editPost(`${suggestionPath(item)}/only-here`, {}, session)
}
