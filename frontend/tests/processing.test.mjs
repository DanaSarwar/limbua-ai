import assert from 'node:assert/strict'
import test from 'node:test'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { createServer } from 'vite'
import { setImmediate } from 'node:timers/promises'
import { prepareReview, PreparationError } from '../src/api.ts'
import { translate } from '../src/i18n.ts'

test('rejected questions remain visible without an answer or acceptance action', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false, ws: false }, appType: 'custom', logLevel: 'silent' })
  try {
    const { default: Notes } = await server.ssrLoadModule('/src/PreparationNotes.tsx')
    const coverage = { candidate_locations: 2, mapped_questions: 0, identified_questions: 1,
      unresolved_questions: 1, proposed_questions: 0, manual_questions: 1, preserved_questions: 0,
      not_applicable_questions: 0, layout_locations: 0, unsupported_locations: 0,
      pending_locations: 2, failed_locations: 0 }
    for (const language of ['en', 'de']) {
      const html = renderToStaticMarkup(createElement(Notes, { language, coverage,
        unresolvedQuestions: [{ question_id: 'R1', label: 'Is the policy documented?', reasons: ['incomplete_choice_group'] }] }))
      assert.match(html, /Is the policy documented/)
      assert.match(html, language === 'en' ? /1 question candidates identified/ : /1 mögliche Fragen erkannt/)
      assert.match(html, language === 'en' ? /No values were written/ : /keine Werte eingetragen/)
      assert.doesNotMatch(html, /<button|AI analysis failed|incomplete_choice_group/)
    }
  } finally { await server.close() }
})

test('capacity failure explains blank answers even after questions were recognized', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false, ws: false }, appType: 'custom', logLevel: 'silent' })
  try {
    const { default: Notes } = await server.ssrLoadModule('/src/PreparationNotes.tsx')
    const coverage = { candidate_locations: 35, mapped_questions: 35, identified_questions: 35,
      unresolved_questions: 0, proposed_questions: 0, manual_questions: 35, preserved_questions: 0,
      not_applicable_questions: 0, layout_locations: 0, unsupported_locations: 0,
      pending_locations: 0, failed_locations: 0 }
    for (const language of ['en', 'de']) {
      const html = renderToStaticMarkup(createElement(Notes, { language, coverage, seconds: 24,
        issues: [{ stage: 'discovery', reason: 'single_request_context_exceeds_limit', reference_ids: [] }] }))
      assert.match(html, language === 'en' ? /cannot hold the complete document/ : /Kapazität der KI-Verbindung/)
      assert.match(html, language === 'en' ? /does not mean the answers are missing/ : /bedeutet nicht, dass die Antworten/)
      assert.match(html, language === 'en' ? /Attempt ended after/ : /Versuch beendet nach/)
      assert.match(html, language === 'en' ? /35 question candidates identified/ : /35 mögliche Fragen erkannt/)
      assert.doesNotMatch(html, /AI analysis failed|No usable question-recognition result|kein nutzbares Ergebnis/i)
    }
  } finally { await server.close() }
})

test('each required part is explained without inserting an answer into a review input', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false, ws: false }, appType: 'custom', logLevel: 'silent' })
  try {
    const { RequiredParts } = await server.ssrLoadModule('/src/ReviewSources.tsx')
    for (const language of ['en', 'de']) {
      const html = renderToStaticMarkup(createElement(RequiredParts, { language, requirements: [
        { quote: 'The assessment is documented', status: 'supported' },
        { quote: 'and the declaration is available.', status: 'unknown' },
      ] }))
      assert.match(html, /assessment is documented/)
      assert.match(html, /declaration is available/)
      assert.match(html, language === 'en' ? /No usable evidence selected/ : /Kein nutzbarer Beleg ausgewählt/)
      assert.doesNotMatch(html, /<input|<textarea|<button/)
    }
  } finally { await server.close() }
})

test('failed analysis rejects with a translated recovery message and never retries automatically', async context => {
  const file = new File(['unchanged questionnaire'], 'sample.docx')
  let calls = 0
  context.mock.method(globalThis, 'fetch', async () => {
    calls += 1
    return new Response(JSON.stringify({ detail: 'Safe API failure message.' }), {
      status: 503, headers: { 'X-Limbua-Preparation-Error': 'aiUnavailable', 'Content-Type': 'application/json' },
    })
  })
  await assert.rejects(prepareReview(file, { product_id: null }), error => {
    assert.ok(error instanceof PreparationError)
    assert.equal(error.messageKey, 'aiUnavailable')
    for (const language of ['en', 'de']) {
      const message = translate(language, error.messageKey)
      assert.match(message, language === 'en' ? /analysis failed/ : /analyse ist fehlgeschlagen/i)
      assert.match(message, language === 'en' ? /file selection and setup are kept/ : /Dateiauswahl und Einstellungen bleiben/)
      assert.doesNotMatch(message, /0 questions|0 Fragen|Safe API failure message/)
    }
    return true
  })
  assert.equal(calls, 1)
  assert.equal(await file.text(), 'unchanged questionnaire')
})

test('timeout, invalid output and capacity errors have separate recovery wording', async context => {
  for (const key of ['aiTimedOut', 'aiInvalidResponse', 'aiCapacityExceeded']) {
    context.mock.method(globalThis, 'fetch', async () => new Response(JSON.stringify({ detail: 'Safe failure.' }), {
      status: key === 'aiCapacityExceeded' ? 422 : 503, headers: { 'X-Limbua-Preparation-Error': key },
    }))
    await assert.rejects(prepareReview(new File(['test'], 'sample.docx'), {}), error => {
      assert.ok(error instanceof PreparationError)
      assert.equal(error.messageKey, key)
      for (const language of ['en', 'de']) {
        assert.ok(translate(language, key).length > 50)
      }
      return true
    })
    context.mock.restoreAll()
  }
})

test('upload sends company setup and cancellation signal, with the original file', async context => {
  const controller = new AbortController()
  const file = new File(['fictional questionnaire'], 'sample.docx')
  let submitted
  context.mock.method(globalThis, 'fetch', async (url, options) => {
    submitted = { url, options }
    return new Response(JSON.stringify({ processing_mode: 'assisted' }), { headers: { 'Content-Type': 'application/json' } })
  })
  const review = await prepareReview(file, { product_id: null }, controller.signal)
  assert.equal(review.processing_mode, 'assisted')
  assert.equal(submitted.url, '/api/reviews')
  assert.equal(submitted.options.signal, controller.signal)
  assert.equal(submitted.options.headers, undefined)
  assert.deepEqual(JSON.parse(submitted.options.body.get('options')), { product_id: null })
  assert.equal(submitted.options.body.get('file').name, 'sample.docx')
  assert.equal(await submitted.options.body.get('file').text(), 'fictional questionnaire')
})

test('cancellation remains a cancellation instead of a server-connection error', async context => {
  const controller = new AbortController()
  controller.abort()
  context.mock.method(globalThis, 'fetch', async () => { throw new DOMException('Canceled', 'AbortError') })
  await assert.rejects(prepareReview(new File(['test'], 'sample.docx'), {}, controller.signal),
    error => error.name === 'AbortError' && !error.message.includes('server'))
})

test('progress polling tolerates the upload race and stops when preparation completes', async context => {
  context.mock.timers.enable({ apis: ['setTimeout'] })
  const updates = []
  let finish
  let header
  let polls = 0
  const progress = { stage: 'interpreting', activity: 'interpretation', state: 'running', elapsed_seconds: 62 }
  context.mock.method(globalThis, 'fetch', async (url, options) => {
    if (url === '/api/reviews') {
      header = options.headers['X-Limbua-Preparation-ID']
      return new Promise(resolve => { finish = resolve })
    }
    assert.equal(url, `/api/preparations/${header}`)
    assert.equal(options.cache, 'no-store')
    polls += 1
    return polls === 1 ? new Response('', { status: 404 }) : new Response(JSON.stringify(progress))
  })
  const pending = prepareReview(new File(['sample'], 'sample.xlsx'), {},
    undefined, value => updates.push(value))
  assert.match(header, /^[a-f0-9-]{36}$/)
  context.mock.timers.tick(250)
  await setImmediate()
  assert.equal(updates.length, 0)
  context.mock.timers.tick(1000)
  await setImmediate()
  assert.deepEqual(updates, [progress])
  finish(new Response(JSON.stringify({ preparation_seconds: 63.4, review_id: 'sample' })))
  const review = await pending
  assert.equal(review.preparation_seconds, 63.4)
  context.mock.timers.tick(5000)
  await setImmediate()
  assert.equal(polls, 2)
})

test('cancel aborts a pending status poll and ignores its late reply', async context => {
  context.mock.timers.enable({ apis: ['setTimeout'] })
  const controller = new AbortController()
  let pollSignal
  let finishPoll
  const updates = []
  context.mock.method(globalThis, 'fetch', async (url, options) => {
    if (url === '/api/reviews') return new Promise((_resolve, reject) => {
      options.signal.addEventListener('abort', () => reject(new DOMException('Canceled', 'AbortError')), { once: true })
    })
    pollSignal = options.signal
    return new Promise(resolve => { finishPoll = resolve })
  })
  const pending = prepareReview(new File(['sample'], 'sample.docx'), {}, controller.signal, value => updates.push(value))
  context.mock.timers.tick(250)
  await setImmediate()
  controller.abort()
  await assert.rejects(pending, error => error.name === 'AbortError')
  assert.equal(pollSignal.aborted, true)
  finishPoll(new Response(JSON.stringify({ stage: 'complete' })))
  await setImmediate()
  context.mock.timers.tick(3000)
  assert.deepEqual(updates, [])
})

test('progress failures do not fail a successful questionnaire', async context => {
  context.mock.timers.enable({ apis: ['setTimeout'] })
  let finish
  context.mock.method(globalThis, 'fetch', async url => {
    if (url === '/api/reviews') return new Promise(resolve => { finish = resolve })
    throw new Error('Status temporarily unavailable')
  })
  const pending = prepareReview(new File(['sample'], 'sample.docx'), {}, undefined, () => assert.fail('No status'))
  context.mock.timers.tick(250)
  await setImmediate()
  finish(new Response(JSON.stringify({ review_id: 'sample' })))
  assert.equal((await pending).review_id, 'sample')
})

test('stages show proposal, correction and verification with completed review duration', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false, ws: false }, appType: 'custom' })
  try {
    const { default: Progress } = await server.ssrLoadModule('/src/PreparationProgress.tsx')
    const { default: Notes } = await server.ssrLoadModule('/src/PreparationNotes.tsx')
    const validating = renderToStaticMarkup(createElement(Progress, { language: 'en',
      progress: { stage: 'validating', activity: 'answers', state: 'running', elapsed_seconds: 50 } }))
    assert.match(validating, /aria-current="step"[^>]*>.*?Verify answers and their placement/)
    assert.doesNotMatch(validating, /Rechecking|Check outstanding questions/)
    for (const language of ['en', 'de']) {
      const progress = renderToStaticMarkup(createElement(Progress, { language, progress: {
        stage: 'interpreting', activity: 'interpretation', } }))
      assert.doesNotMatch(progress, /<progress|\d+%|parts processed|Teilen verarbeitet/)
      assert.equal((progress.match(/aria-current="step"/g) ?? []).length, 1)
      assert.match(progress, language === 'en' ? /proposing supported answers/ : /schlägt belegte Antworten vor/)
      for (const [stage, activity, label] of [
        ['correcting', 'draft_inspection', language === 'en' ? /Inspect and correct the draft/ : /Entwurf prüfen und korrigieren/],
        ['verifying', 'verification', language === 'en' ? /Verify answers and their placement/ : /Antworten und Platzierung überprüfen/],
      ]) {
        const step = renderToStaticMarkup(createElement(Progress, { language, progress: { stage, activity } }))
        assert.match(step, label)
        assert.equal((step.match(/aria-current="step"/g) ?? []).length, 1)
      }
      const waiting = renderToStaticMarkup(createElement(Progress, { language, progress: null }))
      assert.doesNotMatch(waiting, /<progress|\d+%|aria-current/)
      const notes = renderToStaticMarkup(createElement(Notes, { language, seconds: 127.6 }))
      for (const rendered of [notes]) {
        assert.match(rendered, language === 'en' ? /Prepared in.*2 min 07 s/ : /Vorbereitet in.*2 Min\. 07 Sek\./)
      }
    }
  } finally { await server.close() }
})

test('unconfirmed final-check proposals are explained as blank manual answers in both languages', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false, ws: false }, appType: 'custom' })
  try {
    const { default: Notes } = await server.ssrLoadModule('/src/PreparationNotes.tsx')
    for (const language of ['en', 'de']) {
      const rendered = renderToStaticMarkup(createElement(Notes, { language, requestCount: 3,
        issues: [{ stage: 'knowledge', reason: 'agent_evidence_not_supported', field_index: 0 },
          { stage: 'discovery', reason: 'agent_proposal_incomplete' }] }))
      assert.match(rendered, language === 'en' ? /Unconfirmed answers stay blank/ : /Nicht bestätigte Antworten bleiben leer/)
      assert.match(rendered, language === 'en' ? /first AI pass did not finish/ : /erste KI-Durchlauf wurde nicht abgeschlossen/)
      assert.match(rendered, language === 'en' ? /AI requests.*3/ : /KI-Anfragen.*3/)
      assert.match(rendered, /role="alert"/)
    }
  } finally { await server.close() }
})

test('Assisted stages and current coverage explain pending work without an accuracy percentage', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false, ws: false }, appType: 'custom' })
  try {
    const { default: Progress } = await server.ssrLoadModule('/src/PreparationProgress.tsx')
    const { default: Notes } = await server.ssrLoadModule('/src/PreparationNotes.tsx')
    const coverage = { candidate_locations: 8, mapped_questions: 4, proposed_questions: 2,
      manual_questions: 2, preserved_questions: 0, not_applicable_questions: 0,
      layout_locations: 1, unsupported_locations: 1, pending_locations: 2, failed_locations: 1 }
    for (const language of ['en', 'de']) {
      const rendered = renderToStaticMarkup(createElement(Progress, { language, progress: {
        stage: 'interpreting', activity: 'interpretation', } }))
      assert.doesNotMatch(rendered, /<progress|\d+%/)
      assert.equal((rendered.match(/aria-current="step"/g) ?? []).length, 1)
      assert.match(rendered, language === 'en' ? /proposing supported answers/ : /schlägt belegte Antworten vor/)
      const pending = renderToStaticMarkup(createElement(Notes, { language, coverage }))
      assert.match(pending, language === 'en' ? /4 questions mapped/ : /4 Fragen zugeordnet/)
      assert.match(pending, language === 'en' ? /2 other possible answer locations/ : /2 weitere mögliche Antwortstellen/)
      assert.doesNotMatch(pending, /\d+%/)
      const repaired = renderToStaticMarkup(createElement(Notes, { language,
        coverage: { ...coverage, pending_locations: 0, failed_locations: 0, layout_locations: 0 },
        issues: [{ stage: 'discovery', reason: 'discovery_request_failed', field_index: null, reference_ids: [] }],
      }))
      assert.doesNotMatch(repaired, /role="alert"/)
    }
  } finally { await server.close() }
})

test('AI-excluded locations keep an incomplete warning and inspectable native text in the review details', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false, ws: false }, appType: 'custom' })
  try {
    const { default: Notes, preparationIncomplete, preparationNeedsAttention } = await server.ssrLoadModule('/src/PreparationNotes.tsx')
    const issues = [{ stage: 'discovery', reason: 'excluded_native_targets', field_index: null, reference_ids: ['native-hidden-id'] }]
    assert.equal(preparationIncomplete(issues), true)
    const coverage = { candidate_locations: 2, mapped_questions: 1, proposed_questions: 1,
      manual_questions: 0, preserved_questions: 0, not_applicable_questions: 0,
      layout_locations: 1, unsupported_locations: 0, pending_locations: 0, failed_locations: 0 }
    const excludedLocations = [{ target_id: 'native-hidden-id', location: 'DOCX paragraph 3', nearby_text: 'Telephone <script>bad</script>' }]
    for (const language of ['en', 'de']) {
      // The review bar warns, and its details drawer holds this list.
      assert.equal(preparationNeedsAttention({ issues, coverage, excludedLocations }), true)
      const list = renderToStaticMarkup(createElement(Notes, { language, issues, coverage, excludedLocations }))
      for (const rendered of [list]) {
        assert.match(rendered, /role="alert"/)
        assert.match(rendered, /<details class="excluded-locations" open="">/)
        assert.match(rendered, language === 'en' ? /Locations excluded by AI.*\(1\)/ : /Von der KI ausgelassene Stellen.*\(1\)/)
        assert.match(rendered, language === 'en' ? /Paragraph 4/ : /Absatz 4/)
        assert.match(rendered, /Telephone &lt;script&gt;bad&lt;\/script&gt;/)
        assert.doesNotMatch(rendered, /native-hidden-id|<script>|\d+%/)
      }
      const countOnly = renderToStaticMarkup(createElement(Notes, { language, coverage }))
      assert.match(countOnly, /role="alert"/)
    }
  } finally { await server.close() }
})

test('incomplete preparation notes explain the actual state in both languages', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false, ws: false }, appType: 'custom' })
  try {
    const { default: Notes, preparationIncomplete } = await server.ssrLoadModule('/src/PreparationNotes.tsx')
    const issue = { stage: 'discovery', reason: 'discovery_deadline_exhausted', field_index: null, reference_ids: [] }
    assert.equal(preparationIncomplete([issue]), true)
    for (const reason of ['model_refused_discovery', 'model_response_exceeds_limit', 'no_questions_interpreted',
      'single_request_document_exceeds_limit', 'single_request_context_exceeds_limit', 'model_http_429', 'model_http_400']) {
      assert.equal(preparationIncomplete([{ ...issue, reason }]), true)
    }
    assert.equal(preparationIncomplete([{ ...issue, reason: 'unassessed_native_targets' }]), false)
    for (const language of ['en', 'de']) {
      const notes = renderToStaticMarkup(createElement(Notes, { issues: [issue], language }))
      assert.match(notes, /role="alert"/)
      // One visible warning; the technical notes stay collapsed behind "Details".
      assert.match(notes, /<details class="run-details">/)
      assert.match(notes, language === 'en' ? /AI analysis failed/ : /KI-Analyse ist fehlgeschlagen/)
      assert.doesNotMatch(notes, /discovery_deadline_exhausted/)
      const emptyNotes = renderToStaticMarkup(createElement(Notes, { mode: 'assisted',
        issues: [{ ...issue, reason: 'no_questions_interpreted' }], language }))
      assert.match(emptyNotes, language === 'en' ? /did not map any answer fields/ : /keine Antwortfelder/)
      const failedNotes = renderToStaticMarkup(createElement(Notes, { mode: 'assisted',
        issues: [{ ...issue, reason: 'model_http_429' }, { ...issue, stage: 'knowledge', reason: 'answer_not_processed' }], language,
        coverage: { pending_locations: 0, mapped_questions: 1, proposed_questions: 0, manual_questions: 1 } }))
      assert.match(failedNotes, /role="alert"/)
      assert.match(failedNotes, language === 'en' ? /AI service could not complete/ : /KI-Dienst konnte/)
      assert.doesNotMatch(failedNotes, /model_http_429/)
    }
  } finally { await server.close() }
})

test('failed legacy reviews and interrupted partial results are distinct in the preparation notes', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false, ws: false }, appType: 'custom' })
  try {
    const { default: Notes } = await server.ssrLoadModule('/src/PreparationNotes.tsx')
    const issue = { stage: 'discovery', reason: 'discovery_request_failed', field_index: null, reference_ids: [] }
    const coverage = { candidate_locations: 4, mapped_questions: 0, proposed_questions: 0,
      manual_questions: 0, preserved_questions: 0, not_applicable_questions: 0,
      layout_locations: 0, unsupported_locations: 0, pending_locations: 4, failed_locations: 0 }
    for (const language of ['en', 'de']) {
      const issues = [issue, { ...issue, reason: 'no_questions_interpreted' }]
      const notes = renderToStaticMarkup(createElement(Notes, { language, issues, coverage, seconds: 77.4 }))
      for (const markup of [notes]) {
        assert.match(markup, /role="alert"/)
        assert.match(markup, language === 'en' ? /AI analysis failed/ : /KI-Analyse ist fehlgeschlagen/)
        assert.match(markup, language === 'en' ? /Attempt ended after/ : /Versuch beendet nach/)
        assert.doesNotMatch(markup, /0 questions mapped|0 Fragen erkannt|Prepared in|Vorbereitet in|did not map any answer fields|keine Antwortfelder zugeordnet/)
      }
      const partial = renderToStaticMarkup(createElement(Notes, { language, issues: [issue], seconds: 77.4,
        coverage: { ...coverage, mapped_questions: 1, proposed_questions: 1 } }))
      assert.match(partial, language === 'en' ? /1 questions mapped/ : /1 Fragen zugeordnet/)
      assert.match(partial, language === 'en' ? /AI preparation is incomplete/ : /KI-Vorbereitung ist unvollständig/)
      assert.match(partial, language === 'en' ? /Attempt ended after/ : /Versuch beendet nach/)
      assert.doesNotMatch(partial, /AI analysis failed|KI-Analyse ist fehlgeschlagen/)
    }
  } finally { await server.close() }
})

test('failed or canceled polling never marks the processing stages as successfully completed', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false, ws: false }, appType: 'custom' })
  try {
    const { default: Progress } = await server.ssrLoadModule('/src/PreparationProgress.tsx')
    for (const state of ['failed', 'canceled']) for (const language of ['en', 'de']) {
      const markup = renderToStaticMarkup(createElement(Progress, { language,
        progress: { stage: 'complete', activity: 'review', state, elapsed_seconds: 77.4 } }))
      assert.doesNotMatch(markup, /class="done"|aria-current|✓|Collecting suggestions|Vorschläge und Hinweise/)
      assert.match(markup, state === 'failed' ? /role="alert"/ : /role="status"/)
      assert.match(markup, state === 'failed'
        ? language === 'en' ? /AI preparation failed/ : /KI-Vorbereitung ist fehlgeschlagen/
        : language === 'en' ? /Preparation was canceled/ : /Vorbereitung wurde abgebrochen/)
    }
  } finally { await server.close() }
})

test('whole-form preparation shows page rendering, actual request count and unavailable-image guidance', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false, ws: false }, appType: 'custom' })
  try {
    const { default: Progress } = await server.ssrLoadModule('/src/PreparationProgress.tsx')
    const { default: Notes } = await server.ssrLoadModule('/src/PreparationNotes.tsx')
    for (const language of ['en', 'de']) {
      const rendering = renderToStaticMarkup(createElement(Progress, { language, progress: {
        stage: 'preparing', activity: 'rendering', } }))
      assert.match(rendering, language === 'en' ? /Preparing page pictures/ : /Seitenbilder werden/)
      const notes = renderToStaticMarkup(createElement(Notes, { language, requestCount: 3,
        issues: [{ stage: 'discovery', reason: 'document_images_not_supported', field_index: null, reference_ids: [] }],
      }))
      assert.match(notes, language === 'en' ? /AI requests.*<strong>3<\/strong>/ : /KI-Anfragen.*<strong>3<\/strong>/)
      assert.match(notes, language === 'en' ? /Page pictures were unavailable/ : /keine Seitenbilder verwenden/)
      assert.doesNotMatch(notes, /document_images_not_supported/)
    }
  } finally { await server.close() }
})

test('the preparing screen shows the file, the time so far, the current stage and a way to cancel', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false, ws: false }, appType: 'custom', logLevel: 'silent' })
  try {
    const { PreparingScreen } = await server.ssrLoadModule('/src/PreparationProgress.tsx')
    const html = renderToStaticMarkup(createElement(PreparingScreen, { language: 'en', filename: 'Form.docx', seconds: 127,
      progress: { stage: 'correcting', activity: 'draft_inspection', state: 'running', elapsed_seconds: 127 },
      title: 'Preparing suggestions', note: 'No file is created yet.', cancelLabel: 'Cancel', onCancel() {} }))
    for (const text of ['Preparing suggestions', 'Form.docx', '2 min 07 s', 'No file is created yet.', '>Cancel<']) assert.ok(html.includes(text), text)
    assert.match(html, /aria-current="step"[^>]*>.*?Inspect and correct the draft/)
    assert.doesNotMatch(html, /\d+%|<progress/)
  } finally { await server.close() }
})
