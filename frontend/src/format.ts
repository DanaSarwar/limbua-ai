import type { Language } from './i18n'
import type { ReviewField } from './types'

export function formatDuration(seconds: number, language: Language): string {
  const wholeSeconds = Number.isFinite(seconds) ? Math.max(0, Math.floor(seconds)) : 0
  const minutes = Math.floor(wholeSeconds / 60)
  const remaining = String(wholeSeconds % 60).padStart(2, '0')
  return language === 'de' ? `${minutes} Min. ${remaining} Sek.` : `${minutes} min ${remaining} s`
}

export function formatFileSize(bytes: number): string {
  if (bytes < 1024) return '< 1 KB'
  if (bytes < 1024 * 1024) return `${Math.ceil(bytes / 1024)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

export function formatQuestionLabel(label: string): string {
  // Word can split a two-digit table number into separate text runs: "6 3".
  // This is display-only; matching still uses the untouched extracted label.
  return label.replace(/^((?:\d\s+){1,2}\d)(?=\s+\D)/, number => number.replaceAll(' ', ''))
}

export function reviewLocation(location: string, language: Language): string {
  const cell = /^DOCX table cell \(table=(\d+), row=(\d+), cell=(\d+)(?:, paragraph=\d+)?\)$/.exec(location)
  if (cell) return language === 'de'
    ? `Tabelle ${Number(cell[1]) + 1} · Zeile ${Number(cell[2]) + 1} · Spalte ${Number(cell[3]) + 1}`
    : `Table ${Number(cell[1]) + 1} · Row ${Number(cell[2]) + 1} · Column ${Number(cell[3]) + 1}`
  const paragraph = /^DOCX paragraph (\d+)$/.exec(location)
  if (paragraph) return `${language === 'de' ? 'Absatz' : 'Paragraph'} ${Number(paragraph[1]) + 1}`
  const excel = /^XLSX cell \(sheet=(\d+), row=(\d+), column=(\d+)\)$/.exec(location)
  if (excel) {
    let column = Number(excel[3]) + 1
    let letters = ''
    while (column > 0) { column -= 1; letters = String.fromCharCode(65 + column % 26) + letters; column = Math.floor(column / 26) }
    return `${language === 'de' ? 'Blatt' : 'Sheet'} ${Number(excel[1]) + 1} · ${letters}${Number(excel[2]) + 1}`
  }
  return location
}

export function reviewQuestionLabel(row: ReviewField, language: Language): string {
  const label = formatQuestionLabel(row.label)
  if (!/^(?:Position|Name|Telefon \/ Telephone|E-Mail)$/i.test(row.label.trim())) return label
  const group = row.context_labels.at(-2) ?? ''
  const role = row.context_labels.at(-1) ?? ''
  if (!/contact|kontakt|ansprechpartner/i.test(group) || !role) return label
  const localizedRole = role.includes(' / ')
    ? (language === 'de' ? role.split(' / ')[0] : role.split(' / ').at(-1)!)
    : role === 'Primary contact row' ? (language === 'de' ? 'Erstkontakt' : 'Primary contact')
      : role === 'Secondary contact row' ? (language === 'de' ? 'Zweitkontakt' : 'Secondary contact') : role
  const prefix = /24h/i.test(group) ? (language === 'de' ? '24h-Kontakt' : '24h contact')
    : /crisis|krisenfall/i.test(group) ? (language === 'de' ? 'Krisenkontakt' : 'Crisis contact') : ''
  const fieldLabel = row.label === 'Telefon / Telephone' ? (language === 'de' ? 'Telefon' : 'Telephone') : label
  return `${prefix ? `${prefix} · ` : ''}${localizedRole} · ${fieldLabel}`
}

export function formatDayFirst(iso: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso)
  return match ? `${match[3]}.${match[2]}.${match[1]}` : iso
}

export function parseDayFirst(value: string): string | null {
  const match = /^(\d{2})\.(\d{2})\.(\d{4})$/.exec(value.trim())
  if (!match) return null
  const [, day, month, year] = match
  const date = new Date(Date.UTC(Number(year), Number(month) - 1, Number(day)))
  if (date.getUTCFullYear() !== Number(year) || date.getUTCMonth() + 1 !== Number(month) || date.getUTCDate() !== Number(day)) return null
  return `${year}-${month}-${day}`
}
