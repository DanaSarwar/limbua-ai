import type { ReactNode } from 'react'
import type { Language } from '../i18n'
import Icon, { type IconName } from '../ui/Icon'
import limbuaLogo from '../assets/limbua-logo.svg'
import type { KnowledgeNavKey } from '../knowledge/navigation'
import './shell.css'

export type ShellArea = 'questionnaire' | 'history' | KnowledgeNavKey

const copy = {
  en: { questionnaire: 'Questionnaire', knowledge: 'Knowledge', home: 'Overview', review: 'To review', entities: 'Companies', sites: 'Sites',
    products: 'Products', certifications: 'Certificates', people: 'People', sources: 'Documents', advanced: 'Advanced', history: 'History',
    settings: 'Settings', collapse: 'Collapse sidebar', expand: 'Expand sidebar', main: 'Main navigation', homeLink: 'New questionnaire' },
  de: { questionnaire: 'Fragebogen', knowledge: 'Knowledge', home: 'Übersicht', review: 'Zu prüfen', entities: 'Unternehmen', sites: 'Standorte',
    products: 'Produkte', certifications: 'Zertifikate', people: 'Personen', sources: 'Unterlagen', advanced: 'Erweitert', history: 'Verlauf',
    settings: 'Einstellungen', collapse: 'Seitenleiste einklappen', expand: 'Seitenleiste ausklappen', main: 'Hauptnavigation', homeLink: 'Neuer Fragebogen' },
}

const icons: Record<ShellArea, IconName> = {
  questionnaire: 'questionnaire', home: 'overview', review: 'review', entities: 'company', sites: 'site', products: 'product',
  certifications: 'certificate', people: 'people', sources: 'document', advanced: 'advanced', history: 'history',
}
const browse: KnowledgeNavKey[] = ['entities', 'sites', 'products', 'certifications', 'people', 'sources']

/** The one navigation of the app. Collapsed, it keeps only icons so a document review gets the room. */
export default function Sidebar({ language, active, collapsed, reviewCount, questionnaireStatus, historyAvailable, onNavigate, onSettings, onToggle, onHome }: {
  language: Language; active: ShellArea; collapsed: boolean; reviewCount: number | null
  /** One short line under Questionnaire: the open file or what is happening. */
  questionnaireStatus: { text: string; attention: boolean } | null
  historyAvailable: boolean
  onNavigate: (area: ShellArea) => void; onSettings: () => void; onToggle: () => void; onHome: () => void
}) {
  const t = (key: keyof typeof copy.en) => copy[language][key]
  const item = (area: ShellArea, extra?: ReactNode, sub?: string) => <li key={area}>
    <button type="button" className={`nav-item${active === area ? ' active' : ''}`} aria-current={active === area ? 'page' : undefined}
      title={collapsed ? t(area) : undefined} onClick={() => onNavigate(area)}>
      <Icon name={icons[area]} />
      <span className="nav-text"><span>{t(area)}</span>{sub && <small>{sub}</small>}</span>
      {extra}
    </button>
  </li>
  return <nav className={`sidebar${collapsed ? ' collapsed' : ''}`} aria-label={t('main')}>
    <div className="sidebar-top">
      {/* Folded, the fold button covers the logo, so the logo is not a separate stop for the keyboard. */}
      <button type="button" className="sidebar-brand" onClick={onHome} aria-label={t('homeLink')} tabIndex={collapsed ? -1 : undefined}>
        <span className="brand-mark"><img src={limbuaLogo} alt="" /></span><strong>Limbua AI</strong>
      </button>
      <button type="button" className="icon-button nav-toggle" onClick={onToggle} aria-label={t(collapsed ? 'expand' : 'collapse')} title={t(collapsed ? 'expand' : 'collapse')}>
        <Icon name={collapsed ? 'expand' : 'collapse'} /></button>
    </div>
    <ul className="nav-list">
      {item('questionnaire', questionnaireStatus?.attention ? <span className="dot" aria-hidden="true" /> : undefined, questionnaireStatus?.text)}
    </ul>
    <p className="nav-caption">{t('knowledge')}</p>
    <ul className="nav-list">
      {item('home')}
      {item('review', reviewCount ? <span className="count alert" aria-label={`${reviewCount}`}>{reviewCount}</span> : undefined)}
      {browse.map(area => item(area))}
    </ul>
    <ul className="nav-list nav-bottom">
      {historyAvailable && item('history')}
      {item('advanced')}
      <li><button type="button" className="nav-item" title={collapsed ? t('settings') : undefined} onClick={onSettings}>
        <Icon name="settings" /><span className="nav-text"><span>{t('settings')}</span></span></button></li>
    </ul>
  </nav>
}
