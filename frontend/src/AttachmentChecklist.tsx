import { useEffect, useState } from 'react'
import { getExistingAttachments } from './api'
import { formatDayFirst } from './format'
import { translate, type Language, type MessageKey } from './i18n'
import { knowledgeLabel } from './knowledge/labels'
import type { AttachmentTask, ExistingAttachmentFile, Decision, Review } from './types'
import { reviewLocation } from './format'
import Icon from './ui/Icon'

function ExistingFilePicker({ reviewId, task, language, working, onAdd }: {
  reviewId: string; task: AttachmentTask; language: Language; working: boolean
  onAdd: (taskId: string, sourceId: string) => void
}) {
  const t = (key: MessageKey) => translate(language, key)
  const [options, setOptions] = useState<ExistingAttachmentFile[] | null>(null)
  const [selected, setSelected] = useState('')
  const [error, setError] = useState('')
  useEffect(() => {
    let active = true
    void getExistingAttachments(reviewId, task.task_id).then(result => {
      if (active) setOptions(result)
    }).catch(cause => { if (active) setError(cause instanceof Error ? cause.message : t('attachmentUpdateFailed')) })
    return () => { active = false }
  }, [reviewId, task.task_id, language])
  const added = new Set(task.files?.map(file => file.source_id))
  const file = options?.find(option => option.source_id === selected)
  return <div className="saved-file-picker">
    <p className="helper">{t('attachmentExistingHelp')}</p>
    {error ? <p className="input-error" role="alert">{error}</p> : options === null ? <p className="muted">{t('attachmentLoading')}</p>
      : options.length === 0 ? <p className="muted">{t('attachmentLibraryEmpty')}</p> : <>
        <label htmlFor={`certificate-${task.task_id}`}>{t('attachmentSavedFile')}</label>
        <select id={`certificate-${task.task_id}`} value={selected} disabled={working} onChange={event => setSelected(event.target.value)}>
          <option value="">{t('attachmentSelectExisting')}</option>
          {[true, false].map(matches => {
            const group = options.filter(option => option.matches_request === matches)
            return group.length ? <optgroup key={String(matches)} label={t(matches ? 'attachmentRelatedFiles' : 'attachmentAllFiles')}>
              {group.map(option => <option key={option.source_id} value={option.source_id} disabled={!option.available || added.has(option.source_id)}>
                {option.title}{option.valid_until ? ` · ${formatDayFirst(option.valid_until)}` : ''}{option.problem ? ` · ${knowledgeLabel(language, option.problem)}` : ''}{added.has(option.source_id) ? ` · ${t('attachmentAdded')}` : ''}
              </option>)}
            </optgroup> : null
          })}
        </select>
        {file && <div className="saved-file-preview">
          {file.notes && <p>{file.notes}</p>}
          {file.valid_until && <p>{t('validUntil')}: {formatDayFirst(file.valid_until)}</p>}
          <a href={file.source_url} target="_blank" rel="noreferrer">{t('attachmentPreview')} ↗</a>
        </div>}
        <button type="button" className="secondary" disabled={working || !file?.available || added.has(selected)} onClick={() => onAdd(task.task_id, selected)}>{t('attachmentAddSelected')}</button>
      </>}
  </div>
}

export default function AttachmentChecklist({ review, decisions, editedValues, exported, language, workingTask, onSupply, onExisting, onRemove, onUnresolved, onNotApplicable, onSkipRemaining }: {
  review: Review
  decisions: Record<number, Decision>
  editedValues: Record<number, string>
  exported: boolean
  language: Language
  workingTask: string | null
  onSupply: (taskId: string, file: File | null) => void
  onExisting: (taskId: string, sourceId: string) => void
  onRemove: (taskId: string, fileId: string) => void
  onUnresolved: (taskId: string) => void
  onNotApplicable: (taskId: string) => void
  onSkipRemaining: () => void
}) {
  const t = (key: MessageKey) => translate(language, key)
  const [pickerTask, setPickerTask] = useState<string | null>(null)
  const pending = review.attachments.filter(task => task.status === 'missing').length
  const where = (task: AttachmentTask) => `${language === 'de' ? 'Angefordert bei' : 'Requested at'}: ${reviewLocation(task.location, language)}${task.field_index !== null ? ` · ${language === 'de' ? 'Frage' : 'question'} ${task.field_index + 1}` : ''}`
  return <section className="export-card attachment-checklist" aria-labelledby="attachment-title">
    <h2 id="attachment-title">{t('attachmentTitle')} <span className="count">{review.attachments.length}</span></h2>
    <p className="export-card-help">{t('attachmentHelp')}</p>
    {review.attachments.length ? <ul>{review.attachments.map(task => {
      const linked = review.fields.find(row => row.field_index === task.field_index)
      const action = task.field_index !== null ? decisions[task.field_index] : undefined
      const finalAnswer = action === 'edit' && task.field_index !== null ? editedValues[task.field_index]
        : action === 'accept' ? linked?.selected_options[0] ?? linked?.proposed_value : null
      const reviewedNo = finalAnswer?.trim().toLowerCase() === 'no' || finalAnswer?.trim().toLowerCase() === 'nein'
      return <li key={task.task_id}>
        <div className="attachment-head"><strong>{task.instruction}
          {/* Where the form asks for it is detail; it shows on hover or keyboard focus. */}
          <span className="hover-hint" tabIndex={0} role="note" aria-label={where(task)} data-tip={where(task)}><Icon name="info" size={14} /></span></strong><span className={`attachment-status ${task.status}`}>{t(task.status === 'supplied' ? 'attachmentSupplied' : task.status === 'unresolved' ? 'attachmentUnresolved' : task.status === 'not_applicable' ? 'attachmentNotApplicable' : 'attachmentMissing')}</span></div>
        {task.context && <p className="attachment-context">{task.context}</p>}
        {task.files?.map(file => <div className="attachment-selected-file" key={file.file_id}>
          <span className="attachment-filename">{file.filename}</span>
          {file.source_id && <a href={`/api/knowledge/sources/${encodeURIComponent(file.source_id)}/file`} target="_blank" rel="noreferrer">{t('attachmentPreview')} ↗</a>}
          {!exported && <button type="button" className="text-button" disabled={workingTask !== null} onClick={() => onRemove(task.task_id, file.file_id)}>{t('attachmentRemove')}</button>}
        </div>)}
        {!task.files && task.filename && <p className="attachment-filename">{task.filename}</p>}
        {!exported && <>
          <div className="attachment-actions">
            <button type="button" className="secondary" disabled={workingTask !== null} aria-expanded={pickerTask === task.task_id} aria-controls={`picker-${task.task_id}`} onClick={() => setPickerTask(pickerTask === task.task_id ? null : task.task_id)}>{t('attachmentExisting')}</button>
            <label className="secondary attachment-picker">{t('attachmentChoose')}<input type="file" accept=".pdf,.docx,.xlsx,.png,.jpg,.jpeg" disabled={workingTask !== null} onChange={event => { onSupply(task.task_id, event.target.files?.[0] ?? null); event.target.value = '' }} /></label>
            {task.conditional && task.field_index !== null && <button type="button" className="text-button" disabled={workingTask !== null || task.status === 'not_applicable' || !reviewedNo} onClick={() => onNotApplicable(task.task_id)}>{t('attachmentNotApplicableAction')}</button>}
            <button type="button" className="text-button" disabled={workingTask !== null || task.status === 'unresolved'} onClick={() => onUnresolved(task.task_id)}>{t('attachmentLeave')}</button>
          </div>
          {pickerTask === task.task_id && <div id={`picker-${task.task_id}`}><ExistingFilePicker reviewId={review.review_id} task={task} language={language} working={workingTask !== null} onAdd={onExisting} /></div>}
        </>}
      </li>
    })}</ul> : <p className="muted">{t('attachmentNone')}</p>}
    {review.attachments.length > 0 && <div className="attachment-footer"><p className="attachment-file-types">{t('attachmentFileTypes')}</p>
      {!exported && pending > 0 && <button className="secondary" type="button" title={t('attachmentSkipHelp')} disabled={workingTask !== null} onClick={onSkipRemaining}>{t('attachmentSkipRemaining')} ({pending})</button>}
    </div>}
  </section>
}
