import assert from 'node:assert/strict'
import test from 'node:test'
import { setImmediate } from 'node:timers/promises'
import { prepareReview, suggestSetup } from '../src/api.ts'

// The model connection and its key live only on the server (.env and the terminal).
// The browser never chooses an endpoint and never sends a key.

test('preparation sends only the file and the setup, with no model or key header', async context => {
  let captured
  context.mock.method(globalThis, 'fetch', async (url, options) => {
    captured = { url, options }
    return new Response(JSON.stringify({ fields: [] }))
  })
  await prepareReview(new File(['fixture'], 'sample.docx'), { product_id: null })
  assert.equal(captured.url, '/api/reviews')
  assert.equal(captured.options.headers, undefined)
  assert.deepEqual(JSON.parse(captured.options.body.get('options')), { product_id: null })
  assert.deepEqual([...captured.options.body.keys()], ['file', 'options'])
})

test('the setup suggestion sends only the file', async context => {
  let captured
  context.mock.method(globalThis, 'fetch', async (url, options) => {
    captured = { url, options }
    return new Response(JSON.stringify({ respondent: null, products: [], issues: [] }))
  })
  await suggestSetup(new File(['fixture'], 'sample.docx'))
  assert.equal(captured.url, '/api/setup-suggestion')
  assert.equal(captured.options.headers, undefined)
  assert.deepEqual([...captured.options.body.keys()], ['file'])
})

test('progress polling and the upload carry no model headers', async context => {
  context.mock.timers.enable({ apis: ['setTimeout'] })
  let finish
  let polls = 0
  let upload
  context.mock.method(globalThis, 'fetch', async (url, options) => {
    if (url === '/api/reviews') { upload = options; return new Promise(resolve => { finish = resolve }) }
    polls += 1
    assert.equal(options.headers, undefined)
    return new Response(JSON.stringify({ stage: 'interpreting', activity: 'interpretation', state: 'running' }))
  })
  const pending = prepareReview(new File(['fixture'], 'sample.docx'), {}, undefined, () => {})
  context.mock.timers.tick(250)
  await setImmediate()
  assert.equal(polls, 1)
  assert.deepEqual(Object.keys(upload.headers), ['X-Limbua-Preparation-ID'])
  finish(new Response(JSON.stringify({ fields: [] })))
  await pending
})
