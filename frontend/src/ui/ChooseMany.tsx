import { useEffect, useRef, useState } from 'react'
import Icon from './Icon'

type Option = { id: string; label: string }

/** Pick several options from a searchable list of checkboxes; the choice shows as removable chips.
 *  Nothing chosen means "no restriction", which the empty text says in words. */
export default function ChooseMany({ label, options, value, onChange, emptyText, searchText, disabled = false }: {
  label: string; options: Option[]; value: string[]; onChange: (value: string[]) => void
  emptyText: string; searchText: string; disabled?: boolean
}) {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    // Clicking elsewhere closes the list.
    const close = (event: MouseEvent) => { if (!box.current?.contains(event.target as Node)) setOpen(false) }
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [open])
  const chosen = new Set(value)
  const labelOf = (id: string) => options.find(option => option.id === id)?.label ?? id
  const words = query.toLocaleLowerCase().trim()
  const visible = options.filter(option => option.label.toLocaleLowerCase().includes(words))
  const toggle = (id: string) => onChange(chosen.has(id) ? value.filter(item => item !== id) : [...value, id])
  return <div className="choose-many" ref={box}>
    <span className="choose-many-label">{label}</span>
    {/* The whole field opens the list; the arrow button is its keyboard-reachable twin. */}
    <div className={`choose-many-field${disabled ? ' disabled' : ''}`} onClick={() => { if (!disabled) setOpen(!open) }}>
      {value.length ? value.map(id => <span className="chip" key={id}>{labelOf(id)}
        {!disabled && <button type="button" aria-label={`${labelOf(id)} ×`} onClick={event => { event.stopPropagation(); toggle(id) }}><Icon name="close" size={12} /></button>}</span>)
        : <span className="muted">{emptyText}</span>}
      {!disabled && <button type="button" className="choose-many-open" aria-expanded={open} aria-label={label} onClick={event => { event.stopPropagation(); setOpen(!open) }}><Icon name="chevronDown" size={16} /></button>}
    </div>
    {open && <div className="choose-many-menu" role="group" aria-label={label}>
      {options.length > 8 && <label className="search-field"><Icon name="search" size={15} /><input autoFocus type="search" value={query} placeholder={searchText} aria-label={searchText}
        onChange={event => setQuery(event.target.value)} /></label>}
      <ul>{visible.map(option => <li key={option.id}><label className="check"><input type="checkbox" checked={chosen.has(option.id)} onChange={() => toggle(option.id)} />{option.label}</label></li>)}</ul>
    </div>}
  </div>
}
