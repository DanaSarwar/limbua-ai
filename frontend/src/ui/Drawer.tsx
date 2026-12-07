import { useEffect, useRef, type ReactNode } from 'react'
import Icon from './Icon'

/** A side sheet over the current page. Escape or the backdrop closes it; focus moves in and back. */
export default function Drawer({ title, closeLabel, onClose, children, wide = false }: {
  title: string; closeLabel: string; onClose: () => void; children: ReactNode; wide?: boolean
}) {
  const panel = useRef<HTMLElement>(null)
  // The latest onClose, so the effect below runs once and never steals focus from a field.
  const close = useRef(onClose)
  close.current = onClose
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null
    panel.current?.focus()
    const onKey = (event: KeyboardEvent) => { if (event.key === 'Escape') close.current() }
    document.addEventListener('keydown', onKey)
    // The page behind should not scroll while the sheet is open.
    const overflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => { document.removeEventListener('keydown', onKey); document.body.style.overflow = overflow; previous?.focus?.() }
  }, [])
  return <div className="drawer-backdrop" onMouseDown={event => { if (event.target === event.currentTarget) onClose() }}>
    <aside ref={panel} className="drawer" role="dialog" aria-modal="true" aria-label={title} tabIndex={-1} style={wide ? { width: 'min(820px, 100vw)' } : undefined}>
      <header><h2>{title}</h2><button type="button" className="icon-button" onClick={onClose} aria-label={closeLabel}><Icon name="close" /></button></header>
      <div className="drawer-body">{children}</div>
    </aside>
  </div>
}

/** A small centred dialog, for settings and confirmations. */
export function Dialog({ title, closeLabel, onClose, children }: { title: string; closeLabel: string; onClose: () => void; children: ReactNode }) {
  const panel = useRef<HTMLElement>(null)
  // The latest onClose, so the effect below runs once and never steals focus from a field.
  const close = useRef(onClose)
  close.current = onClose
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null
    panel.current?.focus()
    const onKey = (event: KeyboardEvent) => { if (event.key === 'Escape') close.current() }
    document.addEventListener('keydown', onKey)
    return () => { document.removeEventListener('keydown', onKey); previous?.focus?.() }
  }, [])
  return <div className="dialog-backdrop" onMouseDown={event => { if (event.target === event.currentTarget) onClose() }}>
    <section ref={panel} className="dialog" role="dialog" aria-modal="true" aria-label={title} tabIndex={-1}>
      <header><h2>{title}</h2><button type="button" className="icon-button" onClick={onClose} aria-label={closeLabel}><Icon name="close" /></button></header>
      {children}
    </section>
  </div>
}
