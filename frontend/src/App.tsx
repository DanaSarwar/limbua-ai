import { useEffect, useLayoutEffect, useRef, useState, type DragEvent } from 'react'
import { addExistingAttachment, exportEditedDocument, getCatalog, getHealth, leaveAttachmentUnresolved, markAttachmentNotApplicable, prepareReview, removeAttachmentFile, skipRemainingAttachments, suggestSetup, supplyAttachment } from './api'
import AttachmentChecklist from './AttachmentChecklist'
import ExportScreen from './ExportScreen'
import LearningPanel from './LearningPanel'
import DocumentReview from './DocumentReview'
import { PreparingScreen } from './PreparationProgress'
import { prepareEditorExample, PreparationError } from './api'
import { formatDuration, formatFileSize } from './format'
import { translate, type Language, type MessageKey } from './i18n'
import type { Catalog, Choice, ExportResult, Review, SetupSuggestion,
  PreparationProgress as ProgressSnapshot } from './types'
import KnowledgeWorkspace from './knowledge/KnowledgeWorkspace'
import { availableSigner, type EditorIdentity } from './admin/model'
import HistoryWorkspace from './admin/HistoryWorkspace'
import QuestionnaireSetup from './QuestionnaireSetup'
import Sidebar, { type ShellArea } from './shell/Sidebar'
import { Dialog } from './ui/Drawer'
import Icon from './ui/Icon'
import { useKnowledgeData } from './knowledge/useKnowledgeData'
import { navKeyFor, routeForNav, useKnowledgeNavigation, type KnowledgeNavKey } from './knowledge/navigation'

type Step = 'upload' | 'preparing' | 'review' | 'export'
type Area = 'questionnaire' | 'knowledge' | 'history'

const steps: { id: Step; label: MessageKey }[] = [
  { id: 'upload', label: 'upload' },
  { id: 'preparing', label: 'preparation' }, { id: 'review', label: 'review' },
  { id: 'export', label: 'export' },
]

function errorText(cause: unknown, language: Language, fallback: MessageKey): string {
  if (!(cause instanceof Error)) return translate(language, fallback)
  if (cause instanceof PreparationError) return translate(language, cause.messageKey)
  if (language === 'en') return cause.message
  if (cause.message.startsWith('Cannot reach the local Limbua AI server.')) return translate(language, 'serverUnavailable')
  return `${translate(language, fallback)} ${translate(language, 'technicalError')}: ${cause.message}`
}

function optionLabel(options: Choice[], id: string | null | undefined, language: Language, emptyLabel?: string): string {
  if (!id) return emptyLabel ?? translate(language, 'notSelected')
  return options.find(item => item.id === id)?.label ?? id
}

/** The questionnaire steps, shown at the top of the questionnaire pages only. */
function StepsBar({ current, language, filename }: { current: Step; language: Language; filename?: string }) {
  const t = (key: MessageKey) => translate(language, key)
  const active = steps.findIndex(item => item.id === current)
  return <div className="steps-bar">
    <ol aria-label={t('progress')}>{steps.map((item, index) => <li key={item.id} className={index === active ? 'active' : index < active ? 'complete' : ''} aria-current={index === active ? 'step' : undefined}>
      <span className="step-number">{index < active ? '✓' : index + 1}</span><span className="step-label">{t(item.label)}</span>
    </li>)}</ol>
    {filename && <span className="steps-file" title={filename}>{filename}</span>}
  </div>
}

/** Choose the questionnaire: a large drop zone, or once chosen a compact file row that can be changed. */
function FilePicker({ file, language, onFile }: { file: File | null; language: Language; onFile: (file: File | null) => void }) {
  const t = (key: MessageKey) => translate(language, key)
  const [dragging, setDragging] = useState(false)
  const drop = { onDragOver: (event: DragEvent) => { event.preventDefault(); setDragging(true) }, onDragLeave: () => setDragging(false),
    onDrop: (event: DragEvent) => { event.preventDefault(); setDragging(false); if (event.dataTransfer.files[0]) onFile(event.dataTransfer.files[0]) } }
  const input = <input type="file" accept=".docx,.xlsx" aria-label={file ? t('changeFile') : t('drop')} onChange={event => onFile(event.target.files?.[0] ?? null)} />
  if (!file) return <label className={`drop-zone${dragging ? ' dragging' : ''}`} {...drop}>
    <span className="drop-icon" aria-hidden="true"><Icon name="upload" size={26} /></span>
    <strong>{t('drop')}</strong><span>{t('browse')}</span><small>{t('fileLimit')}</small>{input}
  </label>
  const excel = file.name.toLowerCase().endsWith('.xlsx')
  return <div className={`card file-row${dragging ? ' dragging' : ''}`} {...drop}>
    <span className={`file-badge ${excel ? 'excel' : 'word'}`} aria-hidden="true">{excel ? 'XLSX' : 'DOCX'}</span>
    <span className="file-name"><strong title={file.name}>{file.name}</strong><small>{formatFileSize(file.size)}</small></span>
    <label className="secondary small file-change">{t('changeFile')}{input}</label>
  </div>
}

export default function App() {
  const [language, setLanguage] = useState<Language>(() => localStorage.getItem('limbua-language') === 'de' ? 'de' : 'en')
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [editorName, setEditorName] = useState(() => localStorage.getItem('limbua-editor-name') ?? '')
  const editorIdentity: EditorIdentity = { name: editorName.trim() || 'Limbua team' }
  const [knowledgeSavingAvailable, setKnowledgeSavingAvailable] = useState(false)
  const [knowledgeHistoryAvailable, setKnowledgeHistoryAvailable] = useState(false)
  const [knowledgeGeneration, setKnowledgeGeneration] = useState(0)
  const [defaultSigner, setDefaultSigner] = useState(() => localStorage.getItem('limbua-default-signer') ?? '')
  const t = (key: MessageKey) => translate(language, key)
  const [step, setStep] = useState<Step>('upload')
  const [area, setArea] = useState<Area>('questionnaire')
  const knowledge = useKnowledgeData(knowledgeGeneration)
  const knowledgeNav = useKnowledgeNavigation()
  // The sidebar folds to icons on request (remembered) and always during a document review.
  const [sidebarFolded, setSidebarFolded] = useState(() => localStorage.getItem('limbua-sidebar') === 'folded')
  useLayoutEffect(() => { window.scrollTo(0, 0) }, [step, area])
  const [catalog, setCatalog] = useState<Catalog | null>(null)
  const [modelKeyConfigured, setModelKeyConfigured] = useState<boolean | null>(null)
  const [modelKeyRequired, setModelKeyRequired] = useState(true)
  const [reviewFeaturesAvailable, setReviewFeaturesAvailable] = useState<boolean | null>(null)
  const [assistedAvailable, setAssistedAvailable] = useState(false)
  const [progressAvailable, setProgressAvailable] = useState(false)
  const [preparationProgress, setPreparationProgress] = useState<ProgressSnapshot | null>(null)
  const preparationController = useRef<AbortController | null>(null)
  const [elapsedSeconds, setElapsedSeconds] = useState(0)
  useEffect(() => {
    if (step !== 'preparing') return
    setElapsedSeconds(0)
    const started = performance.now()
    const timer = window.setInterval(() => setElapsedSeconds(Math.floor((performance.now() - started) / 1000)), 1000)
    return () => window.clearInterval(timer)
  }, [step])
  useEffect(() => () => preparationController.current?.abort(), [])
  const [file, setFile] = useState<File | null>(null)
  const [product, setProduct] = useState('')
  // Further products when one form covers several; each gets its own product answers.
  const [moreProducts, setMoreProducts] = useState<string[]>([])
  const [respondent, setRespondent] = useState('')   // Knowledge's default company, once the catalog is loaded
  // What the form itself suggests for the setup.
  const [suggestion, setSuggestion] = useState<SetupSuggestion | null>(null)
  const [suggesting, setSuggesting] = useState(false)
  // Which setup fields the employee chose by hand. A ref, because the suggestion arrives
  // seconds later and must see the latest choices, not those at the moment of upload.
  type Touched = { product: boolean; respondent: boolean }
  const touchedNow = useRef<Touched>({ product: false, respondent: false })
  function setTouched(update: Touched | ((state: Touched) => Touched)) {
    touchedNow.current = typeof update === 'function' ? update(touchedNow.current) : update
  }
  const [review, setReview] = useState<Review | null>(null)
  const [documentEditorAvailable, setDocumentEditorAvailable] = useState(false)
  const [savedDocumentRevision, setSavedDocumentRevision] = useState<string | null>(null)
  const [prototypeDemo, setPrototypeDemo] = useState(false)
  const [exported, setExported] = useState<ExportResult | null>(null)
  const [working, setWorking] = useState(false)
  const [attachmentWorking, setAttachmentWorking] = useState<string | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    document.documentElement.lang = language
    getHealth().then(data => {
      setModelKeyConfigured(data.model_key_configured); setModelKeyRequired(data.model_key_required !== false); setReviewFeaturesAvailable(data.review_editing === true && data.reviewer_name_optional === true)
      setKnowledgeSavingAvailable(data.knowledge_saving === true); setKnowledgeHistoryAvailable(data.knowledge_history === true)
      setDocumentEditorAvailable(data.document_editor === true); setPrototypeDemo(data.prototype_demo === true)
      setAssistedAvailable(data.assisted_processing === true && data.assisted_workflow === 'three_step_document_agent')
      setProgressAvailable(data.preparation_progress === true)
    })
      .catch(cause => setError(errorText(cause, language, 'serverUnavailable')))
    getCatalog().then(data => {
      setCatalog(data)
      setRespondent(current => current || (data.default_respondent ?? ''))
      const preferred = localStorage.getItem('limbua-default-signer') ?? ''   // no signer until one is chosen
      setDefaultSigner(availableSigner(preferred, data.signers))
    }).catch(cause => setError(errorText(cause, language, 'catalogUnavailable')))
  }, [])

  useEffect(() => {
    if (!catalog) return
    const preferred = availableSigner(defaultSigner, catalog.signers)
    if (preferred !== defaultSigner) {
      setDefaultSigner(preferred)
      localStorage.setItem('limbua-default-signer', preferred)
    }
  }, [catalog, defaultSigner])

  // The one model connection is configured on the server (.env); its key never passes through the browser.
  const selectedKeyReady = !modelKeyRequired || Boolean(modelKeyConfigured)
  const attachmentsPending = review?.attachments.filter(task => task.status === 'missing').length ?? 0

  function changeLanguage(value: Language) {
    localStorage.setItem('limbua-language', value)
    document.documentElement.lang = value
    setLanguage(value)
  }
  function changeDefaultSigner(value: string) {
    localStorage.setItem('limbua-default-signer', value)
    setDefaultSigner(value)
  }

  function reset() {
    preparationController.current?.abort(); preparationController.current = null; setWorking(false)
    setFile(null); setReview(null); setExported(null); setSavedDocumentRevision(null)
    setError(''); setProduct(''); setMoreProducts([]); setStep('upload')
    setRespondent(catalog?.default_respondent ?? ''); setSuggestion(null); setTouched({ product: false, respondent: false })
  }
  const validFile = Boolean(file && file.size <= 50 * 1024 * 1024 && /\.(docx|xlsx)$/i.test(file.name))
  useEffect(() => {
    setSuggestion(null)
    if (!file || !validFile || !selectedKeyReady || reviewFeaturesAvailable !== true) return
    const controller = new AbortController()
    setSuggesting(true)
    suggestSetup(file, controller.signal).then(found => {
      if (controller.signal.aborted) return
      setSuggestion(found)
      // A suggestion fills only fields the employee has not chosen; the hint stays visible.
      if (found.products.length > 0 && !touchedNow.current.product) {
        setProduct(found.products[0].id); setMoreProducts(found.products.slice(1).map(item => item.id))
      }
      if (found.respondent && !touchedNow.current.respondent) setRespondent(found.respondent.id)
    }).catch(() => { if (!controller.signal.aborted) setSuggestion(null) })
      .finally(() => { if (!controller.signal.aborted) setSuggesting(false) })
    return () => { controller.abort(); setSuggesting(false) }
    // The suggestion depends on the file (and on the model being ready); the employee's
    // later choices must not trigger a new request.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [file, selectedKeyReady, reviewFeaturesAvailable])
  /** The main product first, then any further products of a several-product form. */
  function reviewProducts(current: Review) {
    const ids = [...current.context_roles.filter(item => item.role === 'product'),
      ...current.context_roles.filter(item => item.role === 'additional_product')].map(item => item.id)
    return ids.length ? ids.map(id => optionLabel(catalog?.products ?? [], id, language)).join(', ') : t('generalQuestionnaire')
  }
  const prepareBlocker = !file ? t('chooseFileFirst') : !validFile ? t('invalidFile')
    : !selectedKeyReady ? t('connectModelFirst') : ''

  async function prepare() {
    if (!file || !catalog || reviewFeaturesAvailable !== true) return
    if (!selectedKeyReady) {
      setSettingsOpen(true)
      setError(t('keyBanner'))
      return
    }
    if (!assistedAvailable) {
      setError(language === 'de' ? 'Limbua AI neu starten und die Seite neu laden, um die neue Assisted-Verarbeitung zu nutzen.'
        : 'Restart Limbua AI and reload this page to use the updated Assisted workflow.')
      return
    }
    setError(''); setWorking(true); setStep('preparing')
    setPreparationProgress(null); setElapsedSeconds(0)
    const controller = new AbortController()
    preparationController.current = controller
    try {
      const data = await prepareReview(file, { product_id: product || null, additional_product_ids: product ? moreProducts : [], respondent_id: respondent, signer_id: defaultSigner || null }, controller.signal,
        progressAvailable ? progress => {
          if (preparationController.current === controller && !controller.signal.aborted) setPreparationProgress(progress)
        } : undefined)
      if (controller.signal.aborted) return
      setReview(data); setStep('review'); setSavedDocumentRevision(null)
    } catch (cause) {
      if (!controller.signal.aborted) {
        setError(errorText(cause, language, 'prepareFailed'))
        setStep('upload')
      }
    } finally {
      if (preparationController.current === controller) { preparationController.current = null; setWorking(false) }
    }
  }
  async function approveAndExport() {
    if (!review || !reviewFeaturesAvailable || !savedDocumentRevision || attachmentsPending || working || attachmentWorking !== null) return
    setError(''); setWorking(true)
    try {
      setExported(await exportEditedDocument(review.review_id, savedDocumentRevision))
    } catch (cause) {
      setError(errorText(cause, language, 'exportFailed'))
    } finally { setWorking(false) }
  }

  async function openEditorExample(suffix: 'docx' | 'xlsx') {
    setWorking(true); setError(''); setStep('preparing')
    setPreparationProgress(null); setElapsedSeconds(0)
    const controller = new AbortController()
    preparationController.current = controller
    try {
      const data = await prepareEditorExample(suffix, controller.signal)
      if (controller.signal.aborted) return
      setReview(data); setSavedDocumentRevision(null); setExported(null)
      setFile(null); setStep('review')
    } catch (cause) {
      if (!controller.signal.aborted) { setError(errorText(cause, language, 'prepareFailed')); setStep('upload') }
    } finally {
      if (preparationController.current === controller) { preparationController.current = null; setWorking(false) }
    }
  }

  async function uploadSupportingFile(taskId: string, selected: File | null) {
    if (!review || !selected) return
    setError(''); setAttachmentWorking(taskId)
    try {
      setReview(await supplyAttachment(review.review_id, taskId, selected))
    } catch (cause) {
      setError(errorText(cause, language, 'attachmentUploadFailed'))
    } finally { setAttachmentWorking(null) }
  }
  async function leaveSupportingFileOpen(taskId: string) {
    if (!review) return
    setError(''); setAttachmentWorking(taskId)
    try {
      setReview(await leaveAttachmentUnresolved(review.review_id, taskId))
    } catch (cause) {
      setError(errorText(cause, language, 'attachmentUpdateFailed'))
    } finally { setAttachmentWorking(null) }
  }
  async function addSavedCertificate(taskId: string, sourceId: string) {
    if (!review) return
    setError(''); setAttachmentWorking(taskId)
    try {
      setReview(await addExistingAttachment(review.review_id, taskId, sourceId))
    } catch (cause) {
      setError(errorText(cause, language, 'attachmentUpdateFailed'))
    } finally { setAttachmentWorking(null) }
  }
  async function removeSupportingFile(taskId: string, fileId: string) {
    if (!review) return
    setError(''); setAttachmentWorking(taskId)
    try {
      setReview(await removeAttachmentFile(review.review_id, taskId, fileId))
    } catch (cause) {
      setError(errorText(cause, language, 'attachmentUpdateFailed'))
    } finally { setAttachmentWorking(null) }
  }
  async function skipRemainingSupportingFiles() {
    if (!review) return
    setError(''); setAttachmentWorking('all-missing')
    try {
      setReview(await skipRemainingAttachments(review.review_id))
    } catch (cause) {
      setError(errorText(cause, language, 'attachmentUpdateFailed'))
    } finally { setAttachmentWorking(null) }
  }
  async function skipConditionalFile(taskId: string) {
    if (!review) return
    setError(''); setAttachmentWorking(taskId)
    try {
      setReview(await markAttachmentNotApplicable(review.review_id, taskId))
    } catch (cause) {
      setError(errorText(cause, language, 'attachmentUpdateFailed'))
    } finally { setAttachmentWorking(null) }
  }

  /** A fresh upload screen; asks first when a review or preparation would be lost. */
  function startNewQuestionnaire() {
    const unfinished = step === 'preparing' || (review !== null && !exported) || (file !== null && step !== 'upload')
    if (unfinished && !window.confirm(t('leaveReview'))) return
    if (step !== 'upload' || review) reset()
    setArea('questionnaire')
  }
  function navigate(target: ShellArea) {
    if (target === 'history') { setArea(target); return }
    if (target === 'questionnaire') {
      // From elsewhere it returns to the open work; pressed again inside, it starts a new questionnaire.
      if (area === 'questionnaire' && step !== 'upload') startNewQuestionnaire()
      else setArea('questionnaire')
      return
    }
    knowledgeNav.reset(routeForNav(target as KnowledgeNavKey)); setArea('knowledge')
  }
  const documentReviewOpen = Boolean(review && step === 'review' && area === 'questionnaire')
  const sidebarCollapsed = sidebarFolded || documentReviewOpen
  const activeArea: ShellArea = area === 'knowledge' ? navKeyFor(knowledgeNav.route, knowledge.records) : area
  const questionnaireStatus = step === 'preparing' ? { text: `${t('preparation')} · ${formatDuration(elapsedSeconds, language)}`, attention: false }
    : review && !exported ? { text: review.filename, attention: area !== 'questionnaire' }
    : file ? { text: file.name, attention: false } : null

  function knowledgeChanged() {
    setKnowledgeGeneration(value => value + 1)
    void getCatalog().then(setCatalog).catch(cause => setError(errorText(cause, language, 'catalogUnavailable')))
    // An exported review is finished; only an open one would export against old Knowledge.
    if (review && !exported) setError(language === 'de' ? 'Knowledge wurde geändert. Vor dem Export eine neue Prüfung vorbereiten.' : 'Knowledge changed. Prepare a new review before exporting.')
  }

  return <div className={`app-frame${sidebarCollapsed ? ' collapsed' : ''}${documentReviewOpen ? ' document-workbench-open' : ''}`}>
    <Sidebar language={language} active={activeArea} collapsed={sidebarCollapsed} reviewCount={knowledge.snapshot ? knowledge.toReview.length + knowledge.learning.length : null}
      questionnaireStatus={questionnaireStatus} historyAvailable={knowledgeHistoryAvailable} onNavigate={navigate} onHome={startNewQuestionnaire}
      onSettings={() => setSettingsOpen(true)}
      onToggle={() => { const folded = !sidebarCollapsed; setSidebarFolded(folded); localStorage.setItem('limbua-sidebar', folded ? 'folded' : 'open') }} />
    {settingsOpen && <Dialog title={t('settings')} closeLabel={t('close')} onClose={() => setSettingsOpen(false)}>
      <label className="field"><span>{t('language')}</span><select value={language} onChange={event => changeLanguage(event.target.value as Language)}><option value="en">English</option><option value="de">Deutsch</option></select></label>
      <label className="field"><span>{t('defaultSigner')}</span><select value={defaultSigner} onChange={event => changeDefaultSigner(event.target.value)}><option value="">{t('notSelected')}</option>{catalog?.signers.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}</select></label>
      <label className="field"><span>{t('editorName')}</span><input maxLength={120} value={editorName} onChange={event => { setEditorName(event.target.value); localStorage.setItem('limbua-editor-name', event.target.value) }} placeholder="Limbua team" /></label>
      <div className="settings-key"><strong>{t('apiKey')}</strong><p>{!modelKeyRequired ? t('keyNotRequired') : modelKeyConfigured ? t('keyReady') : t('keyMissing')}</p><small>{modelKeyRequired ? t('keyHelp') : t('keyNotRequiredHelp')}</small></div>
    </Dialog>}
    <div className="app-main">
    {area === 'questionnaire' && !documentReviewOpen && <StepsBar current={step} language={language} filename={review?.filename} />}
    <main className={step === 'review' ? 'document-review-page' : 'page-shell'} style={area !== 'questionnaire' ? { display: 'none' } : undefined}>
    {prototypeDemo && <div className="document-demo-banner">{language === 'de' ? 'Editor-Demo mit synthetischen Formularen und simulierten Vorschlägen. Keine KI-Anfrage oder Genauigkeitsmessung.' : 'Editor demo with synthetic forms and simulated suggestions. No AI request or accuracy measurement.'}</div>}
    {/* Messages sit above the page content, at its width. */}
    <div className="flow-banners">
    {error && <div className="error-banner" role="alert"><strong>{t('actionNeeded')}</strong><span>{error}</span><button type="button" onClick={() => setError('')} aria-label={t('dismiss')}>×</button></div>}
    {reviewFeaturesAvailable === false && <div className="error-banner" role="alert"><strong>{t('serverUpdateNeeded')}</strong><span>{t('serverUpdateHelp')}</span></div>}
    {modelKeyConfigured !== null && !selectedKeyReady && <div className="error-banner" role="status"><strong>{t('matchingUnavailable')}</strong><span>{t('keyBanner')}</span></div>}
    </div>
    {step === 'upload' && <section className="flow-page start-page">
      {prototypeDemo && <div className="card demo-card"><h2>{language === 'de' ? 'Beispielformular öffnen' : 'Open a sample questionnaire'}</h2><p>{language === 'de' ? 'Mit erfundenen Firmendaten. Direkt im Dokument bearbeiten, speichern und die Download-Datei prüfen.' : 'Uses fictional company records. Edit directly in the document, save, and check the downloaded file.'}</p><div className="demo-actions"><button className="primary" disabled={working} onClick={() => void openEditorExample('docx')}>Word example</button><button className="secondary" disabled={working} onClick={() => void openEditorExample('xlsx')}>Excel example</button></div></div>}
      <header className="flow-head"><h1>{t('startTitle')}</h1><p>{t('startLead')}</p></header>
      <FilePicker file={file} language={language} onFile={chosen => { setFile(chosen); setTouched({ product: false, respondent: false }) }} />
      {catalog && <QuestionnaireSetup language={language} products={catalog.products} respondents={catalog.entities}
        product={product} moreProducts={moreProducts} respondent={respondent} suggestion={suggestion} suggesting={suggesting}
        onProduct={value => {
          setProduct(value); setMoreProducts(items => items.filter(item => item !== value))
          setTouched(state => ({ ...state, product: true }))
        }}
        onMoreProducts={values => { setMoreProducts(values); setTouched(state => ({ ...state, product: true })) }}
        onRespondent={value => { setRespondent(value); setTouched(state => ({ ...state, respondent: true })) }} />}
      <div className="start-actions">
        <button className="primary large" disabled={Boolean(prepareBlocker) || !catalog || reviewFeaturesAvailable !== true || working} aria-describedby={prepareBlocker ? 'start-hint' : undefined} onClick={() => void prepare()}>{t('prepare')}<Icon name="arrowRight" size={17} /></button>
        {prepareBlocker && <p id="start-hint" className={file ? 'start-hint error' : 'start-hint'}>{prepareBlocker}</p>}
      </div>
    </section>}

    {step === 'preparing' && <PreparingScreen language={language} filename={file?.name} seconds={elapsedSeconds} progress={preparationProgress}
      title={t('reading')} note={t('noOutput')} cancelLabel={t('cancel')}
      onCancel={() => { preparationController.current?.abort(); preparationController.current = null; setWorking(false); setStep('upload') }} />}

    {review && <div className="document-review-host" style={step !== 'review' ? { display: 'none' } : undefined}>
      <DocumentReview review={review} language={language} active={step === 'review' && area === 'questionnaire'} available={documentEditorAvailable}
        scope={[reviewProducts(review), catalog?.entities.find(item => item.id === review.context_roles.find(role => role.role === 'respondent')?.id)?.label].filter(Boolean).join(' · ')}
        onDirty={() => setSavedDocumentRevision(null)}
        onContinue={revision => { setSavedDocumentRevision(revision); setError(''); setStep('export') }} />
    </div>}

    {step === 'export' && review && <ExportScreen review={review} language={language} documentSaved={Boolean(savedDocumentRevision)} attachmentsPending={attachmentsPending}
      products={reviewProducts(review)} respondent={catalog?.entities.find(item => item.id === review.context_roles.find(role => role.role === 'respondent')?.id)?.label ?? ''}
      exported={exported} working={working}
      canExport={Boolean(reviewFeaturesAvailable) && Boolean(savedDocumentRevision) && attachmentsPending === 0 && !working && attachmentWorking === null}
      attachments={<AttachmentChecklist review={review} decisions={{}} editedValues={{}} exported={Boolean(exported)} language={language} workingTask={attachmentWorking} onSupply={(taskId, selected) => void uploadSupportingFile(taskId, selected)} onExisting={(taskId, sourceId) => void addSavedCertificate(taskId, sourceId)} onRemove={(taskId, fileId) => void removeSupportingFile(taskId, fileId)} onUnresolved={taskId => void leaveSupportingFileOpen(taskId)} onNotApplicable={taskId => void skipConditionalFile(taskId)} onSkipRemaining={() => void skipRemainingSupportingFiles()} />}
      learning={knowledgeSavingAvailable ? <LearningPanel key={review.review_id} reviewId={review.review_id} language={language}
        editorIdentity={editorIdentity} onRead={knowledgeChanged}
        onReview={() => { knowledgeNav.reset({ view: 'review', tab: 'learning' }); setArea('knowledge') }} /> : undefined}
      onExport={() => void approveAndExport()} onBack={() => setStep('review')} onReset={reset} />}
  </main>
    {area === 'knowledge' && <KnowledgeWorkspace language={language} data={knowledge} nav={knowledgeNav} editorIdentity={editorIdentity}
      savingAvailable={knowledgeSavingAvailable} onKnowledgeChanged={knowledgeChanged} onOpenHistory={knowledgeHistoryAvailable ? () => setArea('history') : undefined} />}
    {area === 'history' && knowledgeHistoryAvailable && <HistoryWorkspace language={language} editorIdentity={editorIdentity} refreshSignal={knowledgeGeneration} onSaved={knowledgeChanged} />}
    </div>
  </div>
}
