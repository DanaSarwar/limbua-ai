import assert from 'node:assert/strict'
import test from 'node:test'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { createServer } from 'vite'
import { exportEditedDocument, openDocumentEditor, saveEditorDocument } from '../src/api.ts'
import { waitForEditorSave } from '../src/editorSave.ts'
import { translate } from '../src/i18n.ts'

test('document approval sends only the saved revision and explicit approval', async context => {
  const calls = []
  context.mock.method(globalThis, 'fetch', async (url, options) => {
    calls.push([url, options])
    return new Response(JSON.stringify({}), { headers: { 'Content-Type': 'application/json' } })
  })
  await openDocumentEditor('review')
  await saveEditorDocument('review', true)
  await exportEditedDocument('review', 'saved-revision')
  assert.equal(calls[0][0], '/api/reviews/review/editor')
  assert.deepEqual(JSON.parse(calls[1][1].body), { expect_changes: true })
  assert.deepEqual(JSON.parse(calls[2][1].body), { saved_revision: 'saved-revision', approved: true })
  assert.equal(calls[2][0], '/api/reviews/review/export-document')
})

test('an old successful save does not approve current unsaved changes', async () => {
  const statuses = [
    { pending: false, saved_revision: 'old', error: null },
    { pending: true, saved_revision: 'old', error: null },
    { pending: false, saved_revision: 'current', error: null },
  ]
  let pauses = 0
  assert.equal(await waitForEditorSave('current', async () => statuses.shift(), 'Timed out', async () => { pauses += 1 }), 'current')
  assert.equal(pauses, 2)
})

test('failed save and absent callback prevent continuing to approval', async () => {
  await assert.rejects(waitForEditorSave('current', async () => ({ pending: false, saved_revision: 'old', error: 'Save failed' }), 'Timed out'), /Save failed/)
  await assert.rejects(waitForEditorSave('current', async () => ({ pending: true, saved_revision: 'old', error: null }), 'Timed out', async () => {}, 2), /Timed out/)
})

const proposal = { field_index: 0, label: 'Company name', context_labels: ['Supplier details'], answer_type: 'text', location: 'Table 1, row 2', status: 'proposed', proposed_value: 'Example Ltd', selected_options: [], reason: null, editable: true,
  sources: [{ fact_id: 'company.name', source_id: 'reference', title: 'Approved company reference', evidence_locator: 'Page 2', valid_until: '2027-09-04', review_due: null, origin: 'evidence' },
    { fact_id: 'company.name', source_id: 'other', title: 'Second reference', evidence_locator: null, valid_until: null, review_due: null, origin: 'evidence' }] }
const manual = { ...proposal, field_index: 1, label: 'Describe customer process', status: 'manual_review', proposed_value: null, sources: [], reason: 'no_safe_match' }

test('the review is the document: counts, how-to, one continue action and no question list', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false, ws: false }, appType: 'custom', logLevel: 'silent' })
  try {
    const { default: DocumentReview } = await server.ssrLoadModule('/src/DocumentReview.tsx')
    const review = { review_id: 'review', filename: 'Example.docx', fields: [proposal, manual, { ...manual, field_index: 2, status: 'preserved' }] }
    for (const language of ['en', 'de']) {
      const markup = renderToStaticMarkup(createElement(DocumentReview, { review, language, active: true, scope: 'Product · Company', onContinue() {} }))
      assert.ok(markup.includes('limbua-document-editor'))
      assert.match(markup, /class="swatch suggested"[^]*?<strong>1<\/strong>/)
      assert.match(markup, /class="swatch attention"[^]*?<strong>1<\/strong>/)
      assert.ok(markup.includes(language === 'en' ? 'blanks the system missed' : 'übersehene Leerfelder'))
      assert.ok(markup.includes(language === 'en' ? 'do not update while you type' : 'ändern sich beim Tippen nicht'))
      assert.ok(markup.includes(language === 'en' ? 'Continue to approval' : 'Weiter zur Freigabe'))
      assert.doesNotMatch(markup, /Expand view|Use the question list|Fragenliste|Accept suggestion/)
      assert.ok(markup.includes('Product · Company'))
    }
    // Without the editor, the review explains how to start it instead of falling back to a list.
    const down = renderToStaticMarkup(createElement(DocumentReview, { review, language: 'en', active: true, available: false, onContinue() {} }))
    assert.match(down, /document editor is not running/)
    assert.match(down, /scripts\.start_onlyoffice/)
    assert.doesNotMatch(down, /limbua-document-editor/)
  } finally { await server.close() }
})

test('each comment is a short summary for the employee and ends with a trace for the developer', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false, ws: false }, appType: 'custom', logLevel: 'silent' })
  try {
    const { reviewNote, reviewNotes } = await server.ssrLoadModule('/src/reviewNotes.ts')
    for (const language of ['en', 'de']) {
      const suggested = reviewNote(proposal, [], language)
      assert.match(suggested, /: Approved company reference, Page 2, (valid until|gültig bis) 04\.09\.2027 \(\+1/)
      assert.doesNotMatch(suggested, /Example Ltd/)            // the answer itself is visible in the document
      assert.match(suggested.split('\n').at(-1), /^Ref: Q1$/)
      const open = reviewNote(manual, [], language)
      assert.ok(open.includes(translate(language, 'no_safe_match').split('. ')[0]))
      assert.match(open.split('\n').at(-1), /^Ref: Q2 · no_safe_match$/)
      assert.ok(open.split('\n').length <= 3)
      assert.equal(reviewNote({ ...manual, status: 'preserved' }, [], language), null)
      assert.equal(reviewNote({ ...manual, status: 'not_applicable' }, [], language), null)
    }
    assert.deepEqual(Object.keys(reviewNotes({ fields: [proposal, manual, { ...manual, field_index: 2, status: 'preserved' }], diagnostics: [] }, 'en')), ['0', '1'])
  } finally { await server.close() }
})

test('a comment gives one specific reason in one sentence and keeps every code in the trace', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false, ws: false }, appType: 'custom', logLevel: 'silent' })
  try {
    const { reviewNote, firstSentence } = await server.ssrLoadModule('/src/reviewNotes.ts')
    const field = { field_index: 7, label: 'Example certificate?', context_labels: [], answer_type: 'single_choice',
      location: 'DOCX table cell (table=0, row=1, cell=2)', status: 'manual_review', proposed_value: null,
      selected_options: [], sources: [], reason: 'no_safe_match', editable: false }
    const cases = [
      ['uncertain_mapping_or_answer', 'uncertainProposal'], ['named_certificate_answer_conflict', 'certificateProposalMismatch'],
      ['knowledge_reference_not_eligible', 'ineligibleProposal'], ['native_contact_responsibility_answer_conflict', 'contactScopeMismatch'],
      ['agent_verification_missing', 'agentUnverified'], ['certificate_status_not_established', 'certificateStatusUnproven'],
    ]
    assert.equal(firstSentence('One thing. Another thing.'), 'One thing.')
    for (const language of ['en', 'de']) {
      for (const [reason, message] of cases) {
        const issue = { stage: 'knowledge', reason, field_index: field.field_index, reference_ids: [] }
        const note = reviewNote(field, [issue, issue, { ...issue, reason: 'internal_global_detail', field_index: null },
          { ...issue, reason: 'choice_requires_boolean_answer', field_index: field.field_index + 1 }], language)
        const lines = note.split('\n')
        assert.equal(lines.length, 3, `${language}: ${reason}`)
        assert.ok(lines[1].includes(firstSentence(translate(language, message))), `${language}: ${reason}`)
        assert.ok(!note.includes(translate(language, 'no_safe_match')))           // the specific reason replaces the general one
        assert.equal(lines[2], `Ref: Q8 · ${reason} · no_safe_match`)
        assert.doesNotMatch(note, /internal_global_detail|choice_requires_boolean_answer/)
      }
    }
  } finally { await server.close() }
})

test('older reviews and unrecognised diagnostics keep the manual-review explanation', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false, ws: false }, appType: 'custom', logLevel: 'silent' })
  try {
    const { displayReason } = await server.ssrLoadModule('/src/ReviewSources.tsx')
    for (const language of ['en', 'de']) {
      const expected = translate(language, 'no_safe_match')
      assert.equal(displayReason('no_safe_match', language), expected)
      assert.equal(displayReason('no_safe_match', language, [
        { stage: 'knowledge', reason: 'unrecognised_internal_detail', field_index: 0, reference_ids: [] },
      ]), expected)
      assert.equal(displayReason(null, language), translate(language, 'defaultReason'))
    }
  } finally { await server.close() }
})

test('a withheld value is named in the comment and never written as the answer', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false, ws: false }, appType: 'custom', logLevel: 'silent' })
  try {
    const { reviewNote } = await server.ssrLoadModule('/src/reviewNotes.ts')
    const row = { field_index: 0, label: 'Who is responsible?', context_labels: [], answer_type: 'text',
      location: 'Table 1, row 2', status: 'manual_review', proposed_value: null, selected_options: [],
      sources: [], reason: 'no_safe_match', editable: true,
      review_suggestion: { label: 'Approved contact', value: 'Source person', fact_ids: ['contact'],
        sources: [{ fact_id: 'contact', source_id: 'directory', title: 'Verified directory', origin: 'evidence' }] } }
    for (const language of ['en', 'de']) {
      const note = reviewNote(row, [{ stage: 'interpretation', reason: 'native_contact_responsibility_answer_conflict', field_index: 0, reference_ids: [], severity: 'review' }], language)
      assert.match(note, /Approved contact = Source person \(Verified directory\)/)
      assert.ok(note.includes(translate(language, 'contactScopeMismatch').split('. ')[0]))
      assert.equal(note.split('\n').length, 4)
    }
  } finally { await server.close() }
})

test('advisory findings stay in the comment of a suggestion', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false, ws: false }, appType: 'custom', logLevel: 'silent' })
  try {
    const { reviewNote } = await server.ssrLoadModule('/src/reviewNotes.ts')
    const row = { ...proposal, sources: [] }
    const diagnostics = [{ stage: 'interpretation', reason: 'question_target_location_mismatch', field_index: 0, reference_ids: [], severity: 'advisory' }]
    for (const language of ['en', 'de']) {
      const advice = translate(language, 'distantLocationAdvice').split('. ')[0]
      assert.ok(reviewNote(row, diagnostics, language).includes(advice))
      assert.ok(!reviewNote(row, [], language).includes(advice))
    }
  } finally { await server.close() }
})
