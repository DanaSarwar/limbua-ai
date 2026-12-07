import test from 'node:test'
import assert from 'node:assert/strict'
import { translate } from '../src/i18n.ts'

test('German review terminology keeps the chosen product labels', () => {
  assert.equal(translate('de', 'knowledge'), 'Knowledge')
  assert.equal(translate('de', 'supportingSources'), 'QUELLEN')
  assert.equal(translate('de', 'proposalsOpen'), 'Vorschläge noch offen')
  assert.equal(translate('de', 'continueApproval'), 'Zur Freigabe')
})
