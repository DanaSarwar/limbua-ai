import type { Language } from '../i18n'
import Icon from '../ui/Icon'
import { adminLabel } from './labels'
import { employeeLabel } from './employeeLabels'
import type { HistoryEvent } from './model'

type Props = { event: HistoryEvent; language: Language; confirmed: boolean; working: boolean; onConfirm: (value: boolean) => void; onDelete: () => void; onCancel: () => void }

/** Deleting a History entry loses its recovery copies, so it has its own warning and tick. */
export default function HistoryDeletion({ event, language, confirmed, working, onConfirm, onDelete, onCancel }: Props) {
  const t = (key: Parameters<typeof employeeLabel>[1]) => employeeLabel(language, key)
  return <section className="history-delete" aria-label={t('deleteHistory')}>
    <h3>{t('deleteHistory')}</h3>
    <p><strong>{event.reason ?? adminLabel(language, 'restricted')}</strong> · {new Date(event.timestamp).toLocaleString(language === 'de' ? 'de-DE' : 'en-GB')}</p>
    <p className="notice warning">{t('historyWarning')}</p>
    <label className="editor-confirm danger"><input disabled={working} type="checkbox" checked={confirmed} onChange={change => onConfirm(change.target.checked)} /><span>{t('historyConfirm')}</span></label>
    <div className="history-delete-actions">
      <button type="button" className="secondary" disabled={working} onClick={onCancel}>{t('cancel')}</button>
      <button type="button" className="danger-button solid" disabled={working || !confirmed} onClick={onDelete}><Icon name="trash" size={15} />{t('deleteHistory')}</button>
    </div>
  </section>
}
