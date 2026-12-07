export type EditorSaveStatus = { pending: boolean; saved_revision: string | null; error: string | null }

export async function waitForEditorSave(
  revision: string,
  readStatus: () => Promise<EditorSaveStatus>,
  timeoutMessage: string,
  pause: () => Promise<void> = () => new Promise(resolve => setTimeout(resolve, 500)),
  maxPolls = 80,
): Promise<string> {
  for (let poll = 0; poll < maxPolls; poll += 1) {
    const status = await readStatus()
    if (status.error) throw new Error(status.error)
    // A prior save cannot satisfy this particular finish-review action.
    if (!status.pending && status.saved_revision === revision) return revision
    await pause()
  }
  throw new Error(timeoutMessage)
}
