import { useState, type CSSProperties } from 'react'
import { saveKnowledgeChange } from '../api'
import type { Language } from '../i18n'
import Drawer from '../ui/Drawer'
import Icon from '../ui/Icon'
import { knowledgeLabel } from './labels'
import { isEntry, retiredFact, reviewCountsBySubject, sectionKinds, type KnowledgeRecord, type SubjectKind } from './model'
import KnowledgeDetails, { recordTitle } from './KnowledgeDetails'
import KnowledgeHome, { type HomeTile } from './KnowledgeHome'
import SubjectProfile, { Crumbs } from './SubjectProfile'
import ReviewQueue from './ReviewQueue'
import LearningQueue from './LearningQueue'
import PersonPage from './PersonPage'
import { CertificationIndex, CertificationPage, DocumentIndex, DocumentPage, PeopleIndex, SubjectIndex } from './KnowledgeLists'
import type { FactActions } from './FactRow'
import { routeFor, type KnowledgeNavigation, type ListView } from './navigation'
import type { KnowledgeData } from './useKnowledgeData'
import { screenLabel, type ScreenLabel } from './screenLabels'
import './knowledge.css'
import './knowledgeView.css'
import MaintenanceEditor, { type EditorKind } from '../admin/MaintenanceEditor'
import { adminLabel, type AdminMessage } from '../admin/labels'
import { editableCollections, type EditorIdentity } from '../admin/model'
import EmployeeEditor from '../admin/EmployeeEditor'
import RecordDeletion from '../admin/RecordDeletion'
import { employeeLabel } from '../admin/employeeLabels'

type Props = { language: Language; data: KnowledgeData; nav: KnowledgeNavigation; editorIdentity?: EditorIdentity; savingAvailable?: boolean
  onKnowledgeChanged?: () => void; onOpenHistory?: () => void }
type Editor = { kind: EditorKind; record: KnowledgeRecord | null; subject?: { kind: string; id: string } }

const subjectLists: Record<string, SubjectKind> = { entities: 'entities', sites: 'sites', products: 'products' }
const factSubjectKinds: Record<string, string> = { entities: 'entity', sites: 'site', products: 'product' }
const addLabels: Partial<Record<ListView, [AdminMessage, EditorKind | 'employee']>> = {
  entities: ['addCompany', 'entities'], products: ['addProduct', 'products'], people: ['addEmployee', 'employee'],
  sources: ['addSource', 'sources'], certifications: ['addCertificate', 'certifications'],
}

/** Knowledge: the page the sidebar or a link chose, with editing in a side drawer so the page stays in view. */
export default function KnowledgeWorkspace({ language, data, nav, editorIdentity = { name: 'Limbua team' }, savingAvailable = false, onKnowledgeChanged, onOpenHistory }: Props) {
  const t = (key: ScreenLabel) => screenLabel(language, key)
  const at = (key: AdminMessage) => adminLabel(language, key)
  const { snapshot, records, owners, factsBySubject, toReview, people } = data
  const { route } = nav
  const [editor, setEditor] = useState<Editor | null>(null)
  const [employeeEditor, setEmployeeEditor] = useState<{ person: KnowledgeRecord | null } | null>(null)
  const [deletion, setDeletion] = useState<KnowledgeRecord | null>(null)
  const [notice, setNotice] = useState('')
  const [working, setWorking] = useState(false)
  const [reviewReason, setReviewReason] = useState('')
  const [advancedQuery, setAdvancedQuery] = useState('')
  const [advancedKind, setAdvancedKind] = useState('')

  const openRecord = (record: KnowledgeRecord) => { setNotice(''); nav.go(routeFor(record, owners)) }
  const openKey = (key: string) => { const record = records.get(key); if (record) openRecord(record) }
  const closeEditors = () => { setEditor(null); setEmployeeEditor(null); setDeletion(null) }

  /** App-level refresh when the app listens (it also reloads this data); a local reload otherwise. */
  const afterSave = () => { if (onKnowledgeChanged) onKnowledgeChanged(); else void data.refresh() }
  function completed(message = '') {
    closeEditors(); setNotice(message || at('saved')); afterSave()
  }
  function startEditing(record: KnowledgeRecord) {
    setNotice('')
    if (record.kind === 'people') setEmployeeEditor({ person: record })
    else if (editableCollections.includes(record.kind as 'facts')) setEditor({ kind: record.kind as EditorKind, record })
  }
  /** A one-click change from the review queue, saved through the same validated route as any edit. */
  async function quickSave(item: KnowledgeRecord, record: Record<string, unknown>, reason: string, message: string, reuse: boolean) {
    if (!snapshot?.revision) return
    setWorking(true); setNotice('')
    try {
      await saveKnowledgeChange({ expected_revision: snapshot.revision, reason, approved_for_reuse: reuse,
        edits: [{ collection: item.kind === 'certifications' ? 'certifications' : 'facts', identifier: item.id, record }] }, editorIdentity)
      setNotice(message); afterSave()
    } catch (cause) {
      setNotice(`${t('saveFailed')}: ${cause instanceof Error ? cause.message : ''}`)
    } finally { setWorking(false) }
  }
  const factActions: FactActions = {
    onEdit: savingAvailable ? startEditing : undefined,
    onDelete: savingAvailable ? setDeletion : undefined,
    onOpenSource: openKey,
    onOpenSubject: key => nav.go({ view: 'subject', key }),
    onOpenCertificate: key => nav.go({ view: 'certification', key }),
  }

  if (data.failed && !snapshot) return <div className="page"><div className="error-banner" role="alert"><span>{t('failed')}</span><button type="button" onClick={() => void data.refresh()}>{t('retry')}</button></div></div>
  if (!snapshot) return <div className="page"><div className="empty-state" role="status"><div className="spinner" />{t('loading')}</div></div>

  const reviewCounts = reviewCountsBySubject(toReview)
  // Suggestions open first when the reader came from an export, or when they are the only work left.
  const reviewTab = route.view === 'review' && (route.tab === 'learning' || (!toReview.length && data.learning.length)) ? 'learning' : 'knowledge'
  const counts = (kind: SubjectKind) => {
    const items = [...records.values()].filter(record => record.kind === kind && !(record.raw as { external?: boolean }).external)
    return { count: items.length, attention: items.reduce((total, item) => total + (reviewCounts.get(item.key) ?? 0), 0) }
  }
  const tiles: HomeTile[] = [
    { view: 'entities', ...counts('entities') }, { view: 'sites', ...counts('sites') }, { view: 'products', ...counts('products') },
    { view: 'certifications', count: [...records.values()].filter(record => record.kind === 'certifications').length, attention: toReview.filter(item => item.kind === 'certifications').length },
    { view: 'people', count: people.length, attention: toReview.filter(item => item.kind === 'contacts').length },
    { view: 'sources', count: [...records.values()].filter(record => record.kind === 'sources').length, attention: toReview.filter(item => item.kind === 'sources').length },
  ]
  const current = 'key' in route ? records.get(route.key) : undefined
  const backTo = (list: ListView) => nav.canGoBack ? nav.back : () => nav.reset({ view: 'list', list })
  const personOf = (entry: KnowledgeRecord) => records.get(entry.related.catalog?.find(key => key.startsWith('people.')) ?? '')
  const advancedKinds = [...sectionKinds.reference, 'intents']
  const advancedRecords = [...records.values()].filter(record => advancedKinds.includes(record.kind) && (!advancedKind || record.kind === advancedKind)
    && `${record.title} ${record.subtitle} ${record.id}`.toLocaleLowerCase().includes(advancedQuery.toLocaleLowerCase().trim()))
    .sort((a, b) => a.kind.localeCompare(b.kind) || a.title.localeCompare(b.title)).slice(0, 200)
  const add = route.view === 'list' && savingAvailable ? addLabels[route.list] : undefined
  const editorTitle = editor ? editor.record ? `${t('edit')} · ${recordTitle(editor.record, language)}`
    : at(({ facts: 'addFact', entities: 'addCompany', products: 'addProduct', sources: 'addSource', certifications: 'addCertificate' } as Record<string, AdminMessage>)[editor.kind] ?? 'edit') : ''

  return <section className="knowledge-view">
    {notice && route.view !== 'review' && <div className="page" style={{ paddingBottom: 0 }}><p className="notice" role="status"><Icon name="check" size={16} />{notice}</p></div>}

    {route.view === 'home' && <KnowledgeHome snapshot={snapshot} records={records} language={language} reviewItems={toReview} tiles={tiles}
      onSearchOpen={openRecord} onReview={reason => { setReviewReason(reason ?? ''); nav.go({ view: 'review' }) }}
      onTile={view => nav.go({ view: 'list', list: view })} onOpenSource={openKey} onOpenHistory={onOpenHistory} />}

    {route.view === 'review' && <div className="page">
      <header className="page-head"><h1>{t('review')}</h1></header>
      {/* Two kinds of work: Knowledge that needs a decision, and what exported questionnaires suggest learning. */}
      <div className="kv-queue-filters kv-review-tabs" role="tablist" aria-label={t('review')}>
        <button type="button" role="tab" className="chip" aria-selected={reviewTab === 'knowledge'} aria-pressed={reviewTab === 'knowledge'}
          onClick={() => nav.reset({ view: 'review' })}>{t('reviewKnowledgeTab')} {toReview.length}</button>
        <button type="button" role="tab" className="chip" aria-selected={reviewTab === 'learning'} aria-pressed={reviewTab === 'learning'}
          onClick={() => nav.reset({ view: 'review', tab: 'learning' })}>{t('reviewLearningTab')} {data.learning.length}</button>
      </div>
      {reviewTab === 'learning' ? <LearningQueue items={data.learning} language={language} editorIdentity={editorIdentity} onDecided={afterSave} />
      : <ReviewQueue key={reviewReason} items={toReview} records={records} language={language} working={working} notice={notice} initialReason={reviewReason}
        onRetire={fact => void quickSave(fact, retiredFact(fact.raw), `No longer valid (To review): ${fact.title}`, t('retired'), false)}
        onEdit={record => savingAvailable ? startEditing(record) : openRecord(record)} onOpenSource={openKey}
        onOpenSubject={(key, fact) => nav.go({ view: 'subject', key, fact })}
        onOpenContact={record => { const owner = owners[record.related.facts?.[0] ?? '']; if (owner && records.has(owner)) nav.go({ view: 'person', key: owner }); else openRecord(record) }} />}
    </div>}

    {route.view === 'list' && <div className="page">
      <header className="page-head"><h1>{t(route.list)}</h1>
        {add && <div className="actions"><button type="button" className="primary small" onClick={() => {
          setNotice('')
          if (add[1] === 'employee') setEmployeeEditor({ person: null }); else setEditor({ kind: add[1], record: null })
        }}><Icon name="plus" size={16} />{at(add[0])}</button></div>}
      </header>
      {subjectLists[route.list] && <SubjectIndex key={route.list} kind={subjectLists[route.list]} records={records} factsBySubject={factsBySubject} reviewCounts={reviewCounts} language={language} onOpen={key => nav.go({ view: 'subject', key })} />}
      {route.list === 'people' && <PeopleIndex people={people} records={records} language={language} asOf={snapshot.as_of} onOpen={key => nav.go({ view: 'person', key })} />}
      {route.list === 'sources' && <DocumentIndex records={records} language={language} asOf={snapshot.as_of} onOpen={key => nav.go({ view: 'document', key })} />}
      {route.list === 'certifications' && <CertificationIndex records={records} language={language} asOf={snapshot.as_of} onOpen={key => nav.go({ view: 'certification', key })} />}
      {route.list === 'advanced' && <>
        <p className="notice warning">{t('advancedHelp')}</p>
        <div className="toolbar">
          <label className="search-field"><Icon name="search" size={16} /><span className="sr-only">{t('searchList')}</span><input type="search" value={advancedQuery} placeholder={t('searchList')} onChange={event => setAdvancedQuery(event.target.value)} /></label>
          <select value={advancedKind} aria-label={t('kindLabel')} onChange={event => setAdvancedKind(event.target.value)}><option value="">{t('allTypes')}</option>{advancedKinds.map(kind => <option key={kind} value={kind}>{knowledgeLabel(language, kind)}</option>)}</select>
        </div>
        <div className="data-table" role="table" aria-label={t('advanced')} style={{ '--columns': 'minmax(0, 1fr) 200px' } as CSSProperties}>
          {advancedRecords.map(record => <button type="button" role="row" key={record.key} className="data-row" onClick={() => nav.go({ view: 'record', key: record.key })}>
            <span role="cell" className="cell-name"><strong>{recordTitle(record, language)}</strong>{record.subtitle && <small>{record.subtitle}</small>}</span>
            <span role="cell" className="muted">{knowledgeLabel(language, record.kind)}</span>
          </button>)}
          {!advancedRecords.length && <p className="empty-state">{t('noMatches')}</p>}
        </div>
      </>}
    </div>}

    {route.view === 'subject' && current && <SubjectProfile key={current.key} subject={current} facts={factsBySubject.get(current.key) ?? []} records={records} people={people}
      language={language} focusFact={route.fact} actions={factActions} onBack={backTo(current.kind as ListView)}
      onOpenPerson={key => nav.go({ view: 'person', key })}
      onAddFact={savingAvailable ? () => { setNotice(''); setEditor({ kind: 'facts', record: null, subject: { kind: factSubjectKinds[current.kind] ?? current.kind, id: current.id } }) } : undefined} />}
    {route.view === 'document' && current && <DocumentPage key={current.key} source={current} records={records} language={language} asOf={snapshot.as_of} actions={factActions}
      onEdit={savingAvailable ? () => startEditing(current) : undefined} onBack={backTo('sources')} />}
    {route.view === 'certification' && current && <CertificationPage key={current.key} certification={current} records={records} language={language} asOf={snapshot.as_of} actions={factActions}
      onEdit={savingAvailable && !current.flags.includes('restricted') ? () => startEditing(current) : undefined}
      onDelete={savingAvailable && !current.flags.includes('restricted') ? () => setDeletion(current) : undefined}
      onBack={backTo('certifications')} />}
    {route.view === 'person' && current && isEntry(current) && current.kind === 'employee' && <PersonPage key={current.key} person={current} records={records} language={language} asOf={snapshot.as_of}
      onBack={backTo('people')} onOpen={openKey}
      onEdit={savingAvailable ? () => { const person = personOf(current); if (person) setEmployeeEditor({ person }) } : undefined}
      onDelete={savingAvailable ? () => { const person = personOf(current); if (person) setDeletion(person) } : undefined} />}
    {(route.view === 'record' || route.view === 'person' && !(current && isEntry(current) && current.kind === 'employee')) && current && <div className="page">
      <Crumbs parent={t(route.view === 'person' ? 'people' : 'advanced')} current={recordTitle(current, language)} onBack={backTo(route.view === 'person' ? 'people' : 'advanced')} />
      <div className="kv-details">
        <KnowledgeDetails record={current} language={language} records={records} open={openKey} asOf={snapshot.as_of} canGoBack={false} goBack={nav.back}
          actions={savingAvailable && !current.flags.includes('restricted') ? {
            editLabel: at('edit'), deleteLabel: employeeLabel(language, isEntry(current) && current.kind === 'employee' ? 'deleteEmployee' : 'deleteRecord'),
            onEdit: current.kind === 'employee' ? () => { const person = personOf(current); if (person) setEmployeeEditor({ person }) }
              : editableCollections.includes(current.kind as 'facts') ? () => startEditing(current) : undefined,
            onDelete: current.kind === 'employee' ? () => { const person = personOf(current); if (person) setDeletion(person) }
              : ['facts', 'sources', 'products', 'employee_roles', 'employee_assignments'].includes(current.kind) ? () => setDeletion(current) : undefined,
          } : undefined} />
      </div>
    </div>}
    {'key' in route && !current && <div className="page"><div className="card empty-state">{t('noMatches')}<button type="button" className="text-button" onClick={() => nav.reset({ view: 'home' })}>{t('home')}</button></div></div>}

    {editor && <Drawer title={editorTitle} closeLabel={t('close')} onClose={() => setEditor(null)} wide>
      <MaintenanceEditor key={`${editor.kind}.${editor.record?.key ?? 'new'}`} kind={editor.kind} record={editor.record} subject={editor.subject} snapshot={snapshot}
        session={editorIdentity} language={language} savingAvailable={savingAvailable} onClose={() => setEditor(null)} onSaved={() => completed()} />
    </Drawer>}
    {employeeEditor && <Drawer title={employeeEditor.person ? `${t('edit')} · ${employeeEditor.person.title}` : at('addEmployee')} closeLabel={t('close')} onClose={() => setEmployeeEditor(null)} wide>
      <EmployeeEditor person={employeeEditor.person} snapshot={snapshot} editorIdentity={editorIdentity} language={language} onClose={() => setEmployeeEditor(null)} onSaved={() => completed()} />
    </Drawer>}
    {deletion && <Drawer title={`${t('delete')} · ${recordTitle(deletion, language)}`} closeLabel={t('close')} onClose={() => setDeletion(null)}>
      <RecordDeletion record={deletion} snapshot={snapshot} editorIdentity={editorIdentity} language={language} onClose={() => setDeletion(null)}
        onSaved={() => { const removed = deletion.key; completed(employeeLabel(language, 'recordDeleted')); if ('key' in route && route.key === removed) nav.back() }} />
    </Drawer>}
  </section>
}
