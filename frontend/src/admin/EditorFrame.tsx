import type { ReactNode } from 'react'
import type { Language } from '../i18n'
import Icon from '../ui/Icon'
import { adminLabel } from './labels'
import './editor.css'

/** Every Knowledge change has the same two steps: edit, then check the exact change and save it.
 *  The buttons stay at the bottom of the drawer, so the next step is always in reach. */
export default function EditorFrame({ language, checking, working, error, canCheck, onCheck, onBack, onSave, saveLabel, saveDisabled = false, danger = false, children, check }: {
  language: Language
  /** True once the server returned the change preview: the second step. */
  checking: boolean
  working: boolean
  error: string
  canCheck: boolean
  onCheck: () => void
  onBack: () => void
  onSave: () => void
  saveLabel?: string
  saveDisabled?: boolean
  danger?: boolean
  /** The form of the first step. */
  children: ReactNode
  /** What the second step shows: the change and any final confirmation. */
  check: ReactNode
}) {
  const t = (key: Parameters<typeof adminLabel>[1]) => adminLabel(language, key)
  return <div className="editor">
    <ol className="editor-steps">
      <li className={checking ? 'done' : 'active'} aria-current={!checking ? 'step' : undefined}><span>{checking ? <Icon name="check" size={13} /> : 1}</span>{t('stepEdit')}</li>
      <li className={checking ? 'active' : ''} aria-current={checking ? 'step' : undefined}><span>2</span>{t('stepCheck')}</li>
    </ol>
    {error && <div className="error-banner" role="alert">{error}</div>}
    {checking ? <div className="editor-check">{check}</div> : <fieldset disabled={working} className="editor-form">{children}</fieldset>}
    <footer className="editor-footer">
      {checking ? <>
        <button type="button" className="secondary" disabled={working} onClick={onBack}><Icon name="arrowLeft" size={15} />{t('backToEdit')}</button>
        <span className="editor-hint">{t('checkHint')}</span>
        <button type="button" className={danger ? 'danger-button solid' : 'primary'} disabled={working || saveDisabled} onClick={onSave}>
          {working ? t('saving') : saveLabel ?? t('save')}</button>
      </> : <>
        <span className="editor-hint">{t('checkHint')}</span>
        <button type="button" className="primary" disabled={working || !canCheck} onClick={onCheck}>
          {working ? <span className="spinner small" /> : null}{t('checkChange')}<Icon name="arrowRight" size={15} /></button>
      </>}
    </footer>
  </div>
}

/** A titled group of fields inside an editor. */
export function EditorSection({ title, help, children }: { title: string; help?: string; children: ReactNode }) {
  return <section className="editor-section"><h3>{title}</h3>{help && <p className="field-help">{help}</p>}{children}</section>
}
