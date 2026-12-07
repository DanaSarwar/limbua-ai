import { useState } from 'react'
import { previewEmployee, saveKnowledgeChange } from '../api'
import { formatDayFirst, parseDayFirst } from '../format'
import type { Language } from '../i18n'
import { assignmentState, attributeValues, type KnowledgeRecord, type KnowledgeSnapshot } from '../knowledge/model'
import { adminLabel } from './labels'
import { employeeLabel, identifierFromName } from './employeeLabels'
import { ChangeComparison } from './MaintenanceEditor'
import { localToday, type EditorIdentity, type ChangePreview, type ChangeRequest } from './model'
import EditorFrame, { EditorSection } from './EditorFrame'
import Icon from '../ui/Icon'

type RoleDraft = { role_id: string; name: string; aliases: string; start: string; end: string }
type Props = { person: KnowledgeRecord | null; snapshot: KnowledgeSnapshot; editorIdentity: EditorIdentity; language: Language; onClose: () => void; onSaved: () => void }

export default function EmployeeEditor({ person, snapshot, editorIdentity, language, onClose, onSaved }: Props) {
  const t = (key: Parameters<typeof employeeLabel>[1]) => employeeLabel(language, key)
  const at = (key: Parameters<typeof adminLabel>[1]) => adminLabel(language, key)
  const index = new Map(snapshot.records.map(record => [record.key, record]))
  const facts = person?.related.facts ?? []
  const asOf = snapshot.as_of ?? localToday()
  const ownAssignments = snapshot.records.filter(record => record.kind === 'employee_assignments' && record.raw.person_id === person?.id)
  const currentFacts = ownAssignments.length
    ? [...new Set(ownAssignments.filter(record => assignmentState(record.raw, asOf) === 'current').flatMap(record => record.related.facts ?? []))]
    : facts.filter(key => assignmentState(index.get(key)?.raw ?? {}, asOf) === 'current')
  const values = (field: string) => attributeValues(facts, field, index, language).flatMap(item => item.value ? [item.value] : [])
  const currentValues = (field: string) => attributeValues(currentFacts, field, index, language).flatMap(item => item.value ? [item.value] : [])
  const [name, setName] = useState(String(person?.raw.name ?? ''))
  const [email, setEmail] = useState(currentValues('email').length === 1 ? currentValues('email')[0] : '')
  const [phone, setPhone] = useState(currentValues('phone').length === 1 ? currentValues('phone')[0] : '')
  const [position, setPosition] = useState(currentValues('position').length === 1 ? currentValues('position')[0] : '')
  const [effective, setEffective] = useState(formatDayFirst(localToday()))
  const [identifier, setIdentifier] = useState(person?.id ?? '')
  const currentAssignments = snapshot.records.filter(record => record.kind === 'employee_assignments' && assignmentState(record.raw, asOf) !== 'previous')
  const [roles, setRoles] = useState<RoleDraft[]>(() => {
    const own = currentAssignments.filter(record => record.raw.person_id === person?.id)
    return [...new Set(own.map(record => String(record.raw.role_id)))].map(role_id => {
      const assignments = own.filter(record => record.raw.role_id === role_id)
      const ends = [...new Set(assignments.map(record => String(record.raw.valid_until ?? '')))]
      const starts = [...new Set(assignments.map(record => String(record.raw.valid_from ?? '')))]
      const futureStart = starts.length === 1 && starts[0] > asOf ? starts[0] : ''
      return {
        role_id, name: '', aliases: '', start: futureStart ? formatDayFirst(futureStart) : '',
        end: ends.length === 1 && ends[0] ? formatDayFirst(ends[0]) : '',
      }
    })
  })
  const [reason, setReason] = useState('')
  const [confirmed, setConfirmed] = useState(false)
  const [preview, setPreview] = useState<(ChangePreview & { request: ChangeRequest }) | null>(null)
  const [error, setError] = useState('')
  const [working, setWorking] = useState(false)
  const available = snapshot.records.filter(record => record.kind === 'employee_roles')
  function changed(action: () => void) { action(); setPreview(null); setError('') }
  function updateRole(row: number, value: Partial<RoleDraft>) { changed(() => setRoles(current => current.map((role, i) => i === row ? { ...role, ...value } : role))) }
  async function review() {
    const start = parseDayFirst(effective)
    if (!start || roles.some(role => (role.start && !parseDayFirst(role.start)) || (role.end && !parseDayFirst(role.end)))) { setError(t('dateError')); return }
    setWorking(true); setError('')
    try {
      setPreview(await previewEmployee({ expected_revision: snapshot.revision, identifier: identifier || identifierFromName(name), create: !person,
        name, email, phone, position, effective_from: start, reason, confirmed,
        responsibilities: roles.map(role => ({ role_id: role.role_id === '__new__' ? identifierFromName(role.name) : role.role_id,
          name: role.name, aliases: role.aliases.split(',').map(term => term.trim()).filter(Boolean),
          valid_from: role.start ? parseDayFirst(role.start) : start, valid_until: role.end ? parseDayFirst(role.end) : null, shared: false })) }, editorIdentity))
    } catch (cause) { setError(cause instanceof Error ? cause.message : at('failed')) }
    finally { setWorking(false) }
  }
  async function save() {
    if (!preview) return
    setWorking(true); setError('')
    try { await saveKnowledgeChange(preview.request, editorIdentity); onSaved() }
    catch (cause) { setError(cause instanceof Error ? cause.message : at('failed')) }
    finally { setWorking(false) }
  }
  const canCheck = Boolean(name.trim() && reason.trim() && confirmed && parseDayFirst(effective))
    && !roles.some(role => !role.role_id || (role.role_id === '__new__' && !role.name.trim()))
  return <EditorFrame language={language} checking={Boolean(preview)} working={working} error={error} canCheck={canCheck}
    onCheck={() => void review()} onBack={() => setPreview(null)} onSave={() => void save()}
    check={preview && <ChangeComparison preview={preview} language={language} records={snapshot.records} />}>
    <EditorSection title={at('sectionIdentity')} help={t('help')}>
      <div className="maintenance-grid">{([
        ['name', name, setName], ['email', email, setEmail], ['phone', phone, setPhone], ['position', position, setPosition],
      ] as const).map(([field, value, setter]) => <label className="field" key={field}><span>{t(field)}</span><input value={value} list={`employee-${field}-values`} onChange={event => changed(() => setter(event.target.value))} /><datalist id={`employee-${field}-values`}>{values(field).map(item => <option key={item} value={item} />)}</datalist></label>)}</div>
      {['email', 'phone', 'position'].some(field => currentValues(field).length > 1) && <p className="notice warning">{t('variants')}</p>}
      <label className="field"><span>{t('effective')}</span><input inputMode="numeric" placeholder="DD.MM.YYYY" value={effective} onChange={event => changed(() => setEffective(event.target.value))} /><small>{t('dateHelp')}</small></label>
      {!person && <details><summary>{t('technical')}</summary><label className="field"><input aria-label={t('technical')} placeholder={identifierFromName(name)} value={identifier} onChange={event => changed(() => setIdentifier(event.target.value))} /></label></details>}
    </EditorSection>
    <EditorSection title={t('responsibilities')} help={t('replaceHelp')}>
      {roles.map((role, row) => <div className="editor-card" key={row}>
        <div className="maintenance-grid"><label className="field"><span>{t('responsibilities')}</span><select value={role.role_id} onChange={event => updateRole(row, { role_id: event.target.value })}><option value="">—</option>{available.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}<option value="__new__">{t('newResponsibility')}</option></select></label>
          {role.role_id === '__new__' && <><label className="field"><span>{t('responsibilityName')}</span><input value={role.name} onChange={event => updateRole(row, { name: event.target.value })} /></label><label className="field"><span>{t('aliases')}</span><input value={role.aliases} onChange={event => updateRole(row, { aliases: event.target.value })} /></label></>}
          <label className="field"><span>{t('start')}</span><input placeholder={effective} value={role.start} onChange={event => updateRole(row, { start: event.target.value })} /></label>
          <label className="field"><span>{t('end')}</span><input placeholder="DD.MM.YYYY" value={role.end} onChange={event => updateRole(row, { end: event.target.value })} /></label></div>
        <button type="button" className="text-button danger" onClick={() => changed(() => setRoles(current => current.filter((_, i) => i !== row)))}><Icon name="trash" size={14} />{t('remove')}</button>
      </div>)}
      <button type="button" className="text-button" onClick={() => changed(() => setRoles(current => [...current, { role_id: '', name: '', aliases: '', start: '', end: '' }]))}><Icon name="plus" size={15} />{t('addResponsibility')}</button>
    </EditorSection>
    <EditorSection title={t('reason')} help={t('evidenceHelp')}>
      <label className="field"><span>{at('reason')} <span className="required">*</span></span><textarea maxLength={2000} value={reason} placeholder={at('reasonPlaceholder')} onChange={event => changed(() => setReason(event.target.value))} /></label>
      <label className="editor-confirm"><input type="checkbox" checked={confirmed} onChange={event => changed(() => setConfirmed(event.target.checked))} /><span>{t('confirm')}</span></label>
    </EditorSection>
  </EditorFrame>
}
