import test from 'node:test'
import assert from 'node:assert/strict'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { createServer } from 'vite'

const base = { id: '', subtitle: '', values: null, topics: [], flags: [], related: {}, raw: {}, source_url: null }

test('one sidebar names every area, counts To review and marks where the reader is', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom', logLevel: 'silent' })
  try {
    const { default: Sidebar } = await server.ssrLoadModule('/src/shell/Sidebar.tsx')
    const props = { active: 'entities', collapsed: false, reviewCount: 30, questionnaireStatus: { text: 'Form.docx', attention: true }, historyAvailable: true,
      onNavigate() {}, onSettings() {}, onToggle() {}, onHome() {} }
    const english = renderToStaticMarkup(createElement(Sidebar, { ...props, language: 'en' }))
    for (const name of ['Questionnaire', 'Overview', 'To review', 'Companies', 'Sites', 'Products', 'Certificates', 'People', 'Documents', 'History', 'Settings']) assert.ok(english.includes(name), name)
    assert.match(english, /aria-current="page"[^>]*><svg[^]*?Companies/)
    assert.match(english, />30</)
    assert.match(english, /Form\.docx/)
    const german = renderToStaticMarkup(createElement(Sidebar, { ...props, language: 'de', historyAvailable: false }))
    assert.match(german, /Zu prüfen/)
    assert.doesNotMatch(german, /Verlauf/)
    // Folded, names become tooltips so icons stay understandable.
    const folded = renderToStaticMarkup(createElement(Sidebar, { ...props, language: 'en', collapsed: true }))
    assert.match(folded, /title="Companies"/)
  } finally { await server.close() }
})

test('records open on the page that shows them best, and the sidebar knows which entry that is', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom', logLevel: 'silent' })
  try {
    const { routeFor, navKeyFor, routeForNav } = await server.ssrLoadModule('/src/knowledge/navigation.ts')
    const site = { ...base, key: 'sites.ena', kind: 'sites', id: 'ena', title: 'Ena' }
    const fact = { ...base, key: 'facts.phone', kind: 'facts', id: 'phone', related: { subject: ['sites.ena'] } }
    const contact = { ...base, key: 'facts.mike_phone', kind: 'facts', id: 'mike_phone' }
    const records = new Map([[site.key, site]])
    assert.deepEqual(routeFor(fact, {}), { view: 'subject', key: 'sites.ena', fact: 'facts.phone' })
    assert.deepEqual(routeFor(contact, { 'facts.mike_phone': 'views.employees.mike' }), { view: 'person', key: 'views.employees.mike' })
    assert.deepEqual(routeFor({ ...base, key: 'sources.brc', kind: 'sources' }, {}), { view: 'document', key: 'sources.brc' })
    assert.equal(navKeyFor({ view: 'subject', key: 'sites.ena' }, records), 'sites')
    assert.equal(navKeyFor({ view: 'person', key: 'views.employees.mike' }, records), 'people')
    assert.equal(navKeyFor({ view: 'document', key: 'sources.brc' }, records), 'sources')
    assert.deepEqual(routeForNav('review'), { view: 'review' })
    assert.deepEqual(routeForNav('products'), { view: 'list', list: 'products' })
  } finally { await server.close() }
})

test('To review can be narrowed to one reason, and the overview offers the same reasons', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom', logLevel: 'silent' })
  try {
    const { default: Queue, reasonCounts } = await server.ssrLoadModule('/src/knowledge/ReviewQueue.tsx')
    const soon = { ...base, key: 'certifications.bio', kind: 'certifications', id: 'bio', title: 'Bio Suisse', values: { en: 'Yes', de: 'Ja' }, flags: ['approved', 'expires_soon'], raw: { valid_until: '2026-12-10', evidence: [] } }
    const expired = { ...base, key: 'certifications.brc', kind: 'certifications', id: 'brc', title: 'BRC', values: { en: 'Yes', de: 'Ja' }, flags: ['approved', 'expired'], raw: { valid_until: '2025-07-28', evidence: [] } }
    assert.deepEqual(reasonCounts([soon, expired, soon]), [['reasonExpiresSoon', 2], ['reasonExpired', 1]])
    const props = { records: new Map(), language: 'en', working: false, notice: '', onRetire() {}, onEdit() {}, onOpenSource() {}, onOpenSubject() {}, onOpenContact() {} }
    const narrowed = renderToStaticMarkup(createElement(Queue, { ...props, items: [soon, expired], initialReason: 'reasonExpired' }))
    assert.match(narrowed, /1 of 1/)
    assert.match(narrowed, /Its validity date has passed/)
    assert.match(narrowed, /aria-pressed="true"[^>]*>Expired/)
    // A reason with nothing left falls back to every item.
    const fallback = renderToStaticMarkup(createElement(Queue, { ...props, items: [soon], initialReason: 'reasonExpired' }))
    assert.match(fallback, /1 of 1/)
    assert.match(fallback, /It expires within 30 days/)
  } finally { await server.close() }
})
