import test from 'node:test'
import assert from 'node:assert/strict'
import { formatDuration, formatFileSize, formatQuestionLabel, formatDayFirst, parseDayFirst, reviewQuestionLabel } from '../src/format.ts'

test('preparation duration uses minutes and seconds without counting review time', () => {
  assert.equal(formatDuration(0, 'en'), '0 min 00 s')
  assert.equal(formatDuration(59.99, 'en'), '0 min 59 s')
  assert.equal(formatDuration(127.6, 'en'), '2 min 07 s')
  assert.equal(formatDuration(180, 'de'), '3 Min. 00 Sek.')
  assert.equal(formatDuration(-1, 'en'), '0 min 00 s')
  assert.equal(formatDuration(Number.NaN, 'en'), '0 min 00 s')
})

test('file sizes use KB until one MB', () => {
  assert.equal(formatFileSize(0), '< 1 KB')
  assert.equal(formatFileSize(1024), '1 KB')
  assert.equal(formatFileSize(55_000), '54 KB')
  assert.equal(formatFileSize(1024 * 1024), '1.0 MB')
})

test('day-first dates round trip and reject impossible dates', () => {
  assert.equal(formatDayFirst('2026-09-24'), '24.09.2026')
  assert.equal(parseDayFirst('24.09.2026'), '2026-09-24')
  assert.equal(parseDayFirst('29.02.2024'), '2024-02-29')
  assert.equal(parseDayFirst('29.02.2026'), null)
  assert.equal(parseDayFirst('09/24/2026'), null)
  assert.equal(parseDayFirst(''), null)
})

test('split Word question numbers display without internal spaces', () => {
  assert.equal(formatQuestionLabel('6 3 Ist Ihr Unternehmen zertifiziert?'), '63 Ist Ihr Unternehmen zertifiziert?')
  assert.equal(formatQuestionLabel('3 4 Cleaning protocols available?'), '34 Cleaning protocols available?')
  assert.equal(formatQuestionLabel('20 Existing question'), '20 Existing question')
  assert.equal(formatQuestionLabel('6 3 mg of material'), '63 mg of material')
})

test('contact-grid labels retain the responsible role in both languages', () => {
  const accounting = { label: 'E-Mail', context_labels: [
    'Ansprechpartner / Responsible Representatives', 'Buchhaltung / Accounting',
  ] }
  assert.equal(reviewQuestionLabel(accounting, 'en'), 'Accounting · E-Mail')
  assert.equal(reviewQuestionLabel(accounting, 'de'), 'Buchhaltung · E-Mail')
  assert.equal(reviewQuestionLabel({ ...accounting, label: 'Telefon / Telephone' }, 'en'), 'Accounting · Telephone')
  const crisis = { label: 'Position', context_labels: [
    'Kontaktdaten im Not-/ Krisenfall / Contact details in case of crisis/emergency',
    'Secondary contact row',
  ] }
  assert.equal(reviewQuestionLabel(crisis, 'en'), 'Crisis contact · Secondary contact · Position')
  assert.equal(reviewQuestionLabel({ label: 'Name', context_labels: [] }, 'en'), 'Name')
})

test('review locations use human table numbers and spreadsheet cell names', async () => {
  const { reviewLocation } = await import('../src/format.ts')
  assert.equal(reviewLocation('DOCX table cell (table=0, row=2, cell=1)', 'en'), 'Table 1 · Row 3 · Column 2')
  assert.equal(reviewLocation('DOCX paragraph 0', 'de'), 'Absatz 1')
  assert.equal(reviewLocation('XLSX cell (sheet=0, row=11, column=27)', 'en'), 'Sheet 1 · AB12')
  assert.equal(reviewLocation('XLSX cell (sheet=0, row=0, column=0)', 'de'), 'Blatt 1 · A1')
  assert.equal(reviewLocation('Unknown location', 'en'), 'Unknown location')
})
