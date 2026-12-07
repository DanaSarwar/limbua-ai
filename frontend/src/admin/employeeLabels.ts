import type { Language } from '../i18n'

const en = {
  previousContact: 'Previous contact',
  currentContact: 'Current contact', plannedContact: 'Planned contact',
  title: 'Employee', add: 'Add employee', edit: 'Edit employee', name: 'Full name', email: 'Email', phone: 'Telephone', position: 'Formal position',
  help: 'One shared employee directory for every office, respondent and market.',
  effective: 'Effective from', dateHelp: 'Confirm when these details apply. The time of entry is recorded separately.',
  responsibilities: 'Responsibilities', addResponsibility: 'Add responsibility', newResponsibility: 'New responsibility…', responsibilityName: 'Responsibility name', aliases: 'Other wording (comma separated)',
  replaceHelp: 'A responsibility can have several people. Others keep it; of several, the one used last in a questionnaire is filled first.',
  start: 'Starts (optional)', end: 'Ends (optional)', remove: 'Remove',
  confirm: 'I confirm that this employee’s contact details and responsibilities are correct.', reason: 'Confirmation and explanation',
  evidenceHelp: 'Your name, actual date/time and explanation become an internal confirmation source and appear in the employee record and History.',
  variants: 'Recorded details differ. Choose or enter the details you are confirming; earlier records remain inspectable.',
  technical: 'Identifier', dateError: 'Enter a real date as DD.MM.YYYY.',
  deleteRecord: 'Delete record', deleteEmployee: 'Delete employee', recordWarning: 'This removes the selected records from current knowledge. Restoration is available only while their History entry is retained.',
  recordConfirm: 'I confirm deletion of the records shown below.', recordDeleted: 'Records deleted from current knowledge. Their History entry remains available for restoration.',
  deleteHistory: 'Delete History entry', historyWarning: 'This permanently deletes this History entry and its recovery copies. It cannot be undone. Current knowledge is unchanged; other History entries and independent backups remain.',
  historyConfirm: 'I understand that this History entry and its recovery copies will be permanently deleted.', historyDeleted: 'History entry and its recovery copies permanently deleted.', cancel: 'Cancel',
  unknownStart: 'Start date not yet confirmed', superseded: 'Superseded correction',
}
const de: typeof en = {
  previousContact: 'Frühere Kontaktperson',
  currentContact: 'Aktuelle Kontaktperson', plannedContact: 'Geplante Kontaktperson',
  title: 'Mitarbeiter/in', add: 'Mitarbeiter/in hinzufügen', edit: 'Mitarbeiter/in bearbeiten', name: 'Vollständiger Name', email: 'E-Mail', phone: 'Telefon', position: 'Position',
  help: 'Ein gemeinsames Mitarbeiterverzeichnis für alle Büros, antwortenden Unternehmen und Märkte.',
  effective: 'Gültig ab', dateHelp: 'Bestätigen Sie, ab wann diese Angaben gelten. Der Erfassungszeitpunkt wird separat gespeichert.',
  responsibilities: 'Zuständigkeiten', addResponsibility: 'Zuständigkeit hinzufügen', newResponsibility: 'Neue Zuständigkeit…', responsibilityName: 'Bezeichnung der Zuständigkeit', aliases: 'Weitere Formulierungen (durch Komma getrennt)',
  replaceHelp: 'Eine Zuständigkeit kann mehrere Personen haben. Andere behalten sie; von mehreren wird die zuletzt in einem Fragebogen verwendete zuerst eingesetzt.',
  start: 'Beginn (optional)', end: 'Ende (optional)', remove: 'Entfernen',
  confirm: 'Ich bestätige, dass die Kontaktdaten und Zuständigkeiten dieser Person korrekt sind.', reason: 'Bestätigung und Begründung',
  evidenceHelp: 'Ihr Name, der tatsächliche Zeitpunkt und die Begründung werden als interne Bestätigung im Mitarbeiterprofil und in History gespeichert.',
  variants: 'Die gespeicherten Angaben unterscheiden sich. Wählen oder erfassen Sie die Angaben, die Sie bestätigen. Frühere Einträge bleiben einsehbar.',
  technical: 'Kennung', dateError: 'Ein gültiges Datum als TT.MM.JJJJ eingeben.',
  deleteRecord: 'Eintrag löschen', deleteEmployee: 'Mitarbeiter/in löschen', recordWarning: 'Die gezeigten Einträge werden aus dem aktuellen Wissen entfernt. Eine Wiederherstellung ist nur möglich, solange der History-Eintrag erhalten bleibt.',
  recordConfirm: 'Ich bestätige das Löschen der unten gezeigten Einträge.', recordDeleted: 'Einträge aus dem aktuellen Wissen gelöscht. Der History-Eintrag bleibt zur Wiederherstellung erhalten.',
  deleteHistory: 'History-Eintrag löschen', historyWarning: 'Dieser History-Eintrag und seine Wiederherstellungskopien werden endgültig gelöscht. Das ist nicht rückgängig zu machen. Aktuelles Wissen, andere History-Einträge und unabhängige Sicherungen bleiben erhalten.',
  historyConfirm: 'Ich verstehe, dass dieser History-Eintrag und seine Wiederherstellungskopien endgültig gelöscht werden.', historyDeleted: 'History-Eintrag und Wiederherstellungskopien endgültig gelöscht.', cancel: 'Abbrechen',
  unknownStart: 'Beginn noch nicht bestätigt', superseded: 'Ersetzte Korrektur',
}
export function employeeLabel(language: Language, key: keyof typeof en): string { return (language === 'de' ? de : en)[key] }
export function identifierFromName(value: string): string { return value.normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '') }
