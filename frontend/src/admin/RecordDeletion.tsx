import { useState } from 'react'
import { previewRecordDeletion, saveKnowledgeChange } from '../api'
import type { Language } from '../i18n'
import type { KnowledgeRecord, KnowledgeSnapshot } from '../knowledge/model'
import { adminLabel } from './labels'
import { employeeLabel } from './employeeLabels'
import { ChangeComparison } from './MaintenanceEditor'
import type { EditorIdentity, ChangePreview, ChangeRequest } from './model'
import EditorFrame, { EditorSection } from './EditorFrame'

export default function RecordDeletion({ record, snapshot, editorIdentity, language, onClose, onSaved }: { record: KnowledgeRecord; snapshot: KnowledgeSnapshot; editorIdentity: EditorIdentity; language: Language; onClose: () => void; onSaved: () => void }) {
  const t = (key: Parameters<typeof employeeLabel>[1]) => employeeLabel(language, key)
  const at = (key: Parameters<typeof adminLabel>[1]) => adminLabel(language, key)
  const [reason, setReason] = useState('')
  const [preview, setPreview] = useState<(ChangePreview & { request: ChangeRequest }) | null>(null)
  const [confirmed, setConfirmed] = useState(false)
  const [working, setWorking] = useState(false)
  const [error, setError] = useState('')
  async function review() {
    setWorking(true); setError(''); setConfirmed(false)
    try { setPreview(await previewRecordDeletion(record.kind, record.id, snapshot.revision!, reason, editorIdentity)) }
    catch (cause) { setError(cause instanceof Error ? cause.message : at('failed')) }
    finally { setWorking(false) }
  }
  async function remove() {
    if (!preview || !confirmed) return
    setWorking(true); setError('')
    try { await saveKnowledgeChange({ ...preview.request, confirmed_deletion: true }, editorIdentity); onSaved() }
    catch (cause) { setError(cause instanceof Error ? cause.message : at('failed')) }
    finally { setWorking(false) }
  }
  const label = record.kind === 'people' ? t('deleteEmployee') : t('deleteRecord')
  // Deleting has the same two steps; the second step names every record that goes and needs a tick.
  return <EditorFrame language={language} checking={Boolean(preview)} working={working} error={error} canCheck={Boolean(reason.trim())}
    onCheck={() => void review()} onBack={() => { setPreview(null); setConfirmed(false) }} onSave={() => void remove()}
    saveLabel={label} saveDisabled={!confirmed} danger
    check={preview && <>
      <ChangeComparison preview={preview} language={language} records={snapshot.records} />
      <label className="editor-confirm danger"><input disabled={working} type="checkbox" checked={confirmed} onChange={event => setConfirmed(event.target.checked)} /><span>{t('recordConfirm')}</span></label>
    </>}>
    <EditorSection title={`${label}: ${record.title}`}>
      <p className="notice warning">{t('recordWarning')}</p>
      <label className="field"><span>{at('reason')} <span className="required">*</span></span><textarea maxLength={2000} value={reason} onChange={event => { setReason(event.target.value); setPreview(null); setConfirmed(false) }} /></label>
    </EditorSection>
  </EditorFrame>
}
