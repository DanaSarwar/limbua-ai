import { useEffect, useState } from 'react'
import { deleteHistoryEntry, getKnowledgeHistory, previewRestoration, restoreKnowledge } from '../api'
import { formatDayFirst } from '../format'
import type { Language } from '../i18n'
import Drawer from '../ui/Drawer'
import Icon from '../ui/Icon'
import { adminLabel, type AdminMessage } from './labels'
import { type EditorIdentity, type ChangePreview, type HistoryEvent, type HistorySnapshot } from './model'
import { ChangeComparison } from './MaintenanceEditor'
import { employeeLabel } from './employeeLabels'
import EditorFrame, { EditorSection } from './EditorFrame'
import HistoryDeletion from './HistoryDeletion'
import './editor.css'
import './history.css'

type Props = { language: Language; editorIdentity: EditorIdentity; refreshSignal: number; onSaved: () => void }

const extra = {
  en: { search: 'Search changes', today: 'Today', yesterday: 'Yesterday', records: 'records', by: 'by', close: 'Close', noMatches: 'No change matches.' },
  de: { search: 'Änderungen suchen', today: 'Heute', yesterday: 'Gestern', records: 'Einträge', by: 'von', close: 'Schließen', noMatches: 'Keine passende Änderung.' },
}

/** "Today", "Yesterday" or the date, for grouping changes by day. */
export function dayLabel(timestamp: string, language: Language, now = new Date()): string {
  const day = (date: Date) => date.toLocaleDateString('en-CA')
  const yesterday = new Date(now); yesterday.setDate(now.getDate() - 1)
  const date = new Date(timestamp)
  if (day(date) === day(now)) return extra[language].today
  if (day(date) === day(yesterday)) return extra[language].yesterday
  return formatDayFirst(day(date))
}

/** Every saved Knowledge change, newest first. One opens in a drawer with its before/after,
 *  and from there it can be restored or its History entry deleted. */
export default function HistoryWorkspace({ language, editorIdentity, refreshSignal, onSaved }: Props) {
  const t = (key: AdminMessage) => adminLabel(language, key)
  const text = extra[language]
  const [history, setHistory] = useState<HistorySnapshot | null>(null)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [query, setQuery] = useState('')
  const [opened, setOpened] = useState<HistoryEvent | null>(null)
  const [mode, setMode] = useState<'view' | 'restore' | 'delete'>('view')
  const [working, setWorking] = useState(false)
  const [reason, setReason] = useState('')
  const [approved, setApproved] = useState(false)
  const [preview, setPreview] = useState<ChangePreview | null>(null)
  const [restoreDeletionConfirmed, setRestoreDeletionConfirmed] = useState(false)
  const [deleteConfirmed, setDeleteConfirmed] = useState(false)

  async function refresh() {
    setError('')
    try { setHistory(await getKnowledgeHistory()) }
    catch (cause) { setError(cause instanceof Error ? cause.message : t('failed')) }
  }
  useEffect(() => { void refresh() }, [refreshSignal])

  function open(event: HistoryEvent) {
    setOpened(event); setMode('view'); setReason(''); setApproved(false); setPreview(null)
    setRestoreDeletionConfirmed(false); setDeleteConfirmed(false); setError(''); setNotice('')
  }
  const close = () => { if (!working) setOpened(null) }
  async function removeHistory() {
    if (!opened || !history || !deleteConfirmed) return
    setWorking(true); setError('')
    try { await deleteHistoryEntry(opened.id, history.history_revision, editorIdentity); setOpened(null); await refresh(); setNotice(employeeLabel(language, 'historyDeleted')) }
    catch (cause) { setError(cause instanceof Error ? cause.message : t('failed')) }
    finally { setWorking(false) }
  }
  async function reviewRestore() {
    if (!opened || !history) return
    setWorking(true); setError('')
    try { setPreview(await previewRestoration(opened.id, history.revision, reason, approved, editorIdentity)); setRestoreDeletionConfirmed(false) }
    catch (cause) { setError(cause instanceof Error ? cause.message : t('failed')) }
    finally { setWorking(false) }
  }
  async function restore() {
    if (!opened || !preview) return
    setWorking(true); setError('')
    try { await restoreKnowledge(opened.id, preview.revision, reason, approved, editorIdentity, restoreDeletionConfirmed); setOpened(null); setPreview(null); await refresh(); onSaved(); setNotice(t('saved')) }
    catch (cause) { setError(cause instanceof Error ? cause.message : t('failed')) }
    finally { setWorking(false) }
  }

  const words = query.toLocaleLowerCase().trim().split(/\s+/).filter(Boolean)
  const events = (history?.events ?? []).filter(event => words.every(word => `${event.reason ?? ''} ${event.actor_name}`.toLocaleLowerCase().includes(word)))
  const days = [...new Set(events.map(event => dayLabel(event.timestamp, language)))]
  const removesRecords = Boolean(preview?.changes.some(change => change.after === null))
  const time = (timestamp: string) => new Date(timestamp).toLocaleTimeString(language === 'de' ? 'de-DE' : 'en-GB', { hour: '2-digit', minute: '2-digit' })

  return <section className="page history-page">
    <header className="page-head"><h1>{t('history')}</h1></header>
    {history && history.events.length > 0 && <div className="toolbar">
      <label className="search-field"><Icon name="search" size={16} /><span className="sr-only">{text.search}</span><input type="search" value={query} placeholder={text.search} onChange={event => setQuery(event.target.value)} /></label>
    </div>}
    {error && !opened && <div className="error-banner" role="alert"><span>{error}</span><button type="button" onClick={() => void refresh()}>{t('refresh')}</button></div>}
    {notice && <p className="notice" role="status"><Icon name="check" size={16} />{notice}</p>}
    {!history && !error && <div className="empty-state"><div className="spinner" /></div>}
    {history?.events.length === 0 && <div className="card empty-state">{t('emptyHistory')}</div>}
    {history && history.events.length > 0 && !events.length && <div className="card empty-state">{text.noMatches}</div>}
    {days.map(day => <section className="history-day" key={day}>
      <h2>{day}</h2>
      <div className="data-table">{events.filter(event => dayLabel(event.timestamp, language) === day).map(event => <button type="button" className="data-row history-row" key={event.id} onClick={() => open(event)}>
        <time dateTime={event.timestamp}>{time(event.timestamp)}</time>
        <span className="cell-name"><strong className="ellipsis">{event.reason ?? t('restricted')}</strong><small>{text.by} {event.actor_name}</small></span>
        <span className="muted">{event.changes.length} {text.records}</span>
        <Icon name="chevronRight" size={16} />
      </button>)}</div>
    </section>)}

    {opened && <Drawer title={opened.reason ?? t('restricted')} closeLabel={text.close} onClose={close} wide>
      {mode === 'view' && <>
        <p className="history-meta">{[opened.actor_name,
          opened.identity_kind === 'local_declared' ? t('localDeclared') : opened.identity_kind === 'authenticated' ? t('authenticated') : opened.identity_kind.replaceAll('_', ' '),
          new Date(opened.timestamp).toLocaleString(language === 'de' ? 'de-DE' : 'en-GB', { dateStyle: 'medium', timeStyle: 'short' }),
          `${opened.changes.length} ${text.records}`].join(' · ')}</p>
        {error && <div className="error-banner" role="alert">{error}</div>}
        <ChangeComparison language={language} preview={{ revision: opened.revision, changes: opened.changes.filter(change => !change.restricted) }} />
        {opened.changes.some(change => change.restricted) && <p className="notice" style={{ marginTop: 12 }}>{t('restricted')}</p>}
        <div className="editor-footer history-actions">
          <button type="button" className="text-button danger" onClick={() => setMode('delete')}><Icon name="trash" size={15} />{employeeLabel(language, 'deleteHistory')}</button>
          <span className="editor-hint" />
          {opened.restorable && <button type="button" className="primary" onClick={() => setMode('restore')}><Icon name="history" size={16} />{t('restore')}</button>}
        </div>
      </>}
      {mode === 'delete' && <>
        {error && <div className="error-banner" role="alert">{error}</div>}
        <HistoryDeletion event={opened} language={language} confirmed={deleteConfirmed} working={working} onConfirm={setDeleteConfirmed}
          onDelete={() => void removeHistory()} onCancel={() => { setMode('view'); setDeleteConfirmed(false) }} />
      </>}
      {mode === 'restore' && <EditorFrame language={language} checking={Boolean(preview)} working={working} error={error} canCheck={Boolean(reason.trim())}
        onCheck={() => void reviewRestore()} onBack={() => setPreview(null)} onSave={() => void restore()} saveLabel={t('restore')}
        saveDisabled={removesRecords && !restoreDeletionConfirmed}
        check={preview && <>
          <ChangeComparison preview={preview} language={language} />
          {removesRecords && <label className="editor-confirm danger"><input disabled={working} type="checkbox" checked={restoreDeletionConfirmed} onChange={event => setRestoreDeletionConfirmed(event.target.checked)} /><span>{employeeLabel(language, 'recordConfirm')}</span></label>}
        </>}>
        <EditorSection title={t('restore')} help={t('restoreHelp')}>
          <label className="field"><span>{t('reason')} <span className="required">*</span></span><textarea value={reason} maxLength={2000} onChange={event => { setReason(event.target.value); setPreview(null) }} /></label>
          <label className="editor-confirm"><input type="checkbox" checked={approved} onChange={event => { setApproved(event.target.checked); setPreview(null) }} /><span>{t('approval')}</span></label>
          <button type="button" className="text-button" onClick={() => setMode('view')}><Icon name="arrowLeft" size={14} />{t('cancelRestore')}</button>
        </EditorSection>
      </EditorFrame>}
    </Drawer>}
  </section>
}
