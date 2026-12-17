import { useEffect, useRef, useState, type ReactNode } from 'react'
import { canShift, dateKey, localDay, period, presets, rangeLabel, shift, type Period } from '../format'
import { useWorkspace, type Query } from '../workspace'

export function Popup({ label, title, children }: { label: string; title: string; children: (close: () => void) => ReactNode }) {
  const box = useRef<HTMLDivElement>(null)
  const [open, setOpen] = useState(false)
  function close() { setOpen(false) }
  useEffect(() => {
    if (!open) return
    function outside(e: Event) { if (!box.current?.contains(e.target as Node)) setOpen(false) }
    document.addEventListener('pointerdown', outside)
    document.addEventListener('focusin', outside)
    return () => {
      document.removeEventListener('pointerdown', outside)
      document.removeEventListener('focusin', outside)
    }
  }, [open])
  return <div ref={box} className="popup" onKeyDown={e => {
    if (e.key === 'Escape') { close(); box.current?.querySelector('button')?.focus() }
  }}>
    <button className="trigger" onClick={() => setOpen(!open)} aria-expanded={open} aria-label={label}>
      <span>{title}</span>⌄
    </button>
    {open && <div className="popup-content">{children(close)}</div>}
  </div>
}

function Choices({ label, values, options, onChange }: {
  label: string; values: string[]; options: { id: string; name: string }[]; onChange: (items: string[]) => void
}) {
  const first = options.find(o => o.id === values[0])?.name || label
  return <Popup label={label} title={!values.length ? label : first + (values.length > 1 ? ' +' + (values.length - 1) : '')}>
    {() => <>
      <button onClick={() => onChange([])} aria-pressed={!values.length}>{label}</button>
      {options.map(o => <label key={o.id} className="check">
        <input type="checkbox" checked={values.includes(o.id)} onChange={e =>
          onChange(e.target.checked ? [...values, o.id] : values.filter(v => v !== o.id))} />
        {o.name}
      </label>)}
    </>}
  </Popup>
}

export function Calendar({ query, apply }: { query: Period; apply: (next: Period) => void }) {
  const [start, setStart] = useState(dateKey(new Date(query.startMs)))
  const [last, setLast] = useState(dateKey(new Date(query.endMs - 1)))
  const today = dateKey(new Date())
  return <form className="stack" onSubmit={e => {
    e.preventDefault()
    apply(period('custom', localDay(start), localDay(last)))
  }}>
    <div className="presets">
      {(Object.keys(presets) as Period['preset'][]).filter(p => p !== 'custom').map(p =>
        <button type="button" key={p} aria-pressed={p === query.preset} onClick={() => apply(period(p))}>{presets[p]}</button>)}
    </div>
    <div className="dates">
      <label>С<input type="date" required value={start} max={today} onChange={e => setStart(e.target.value)} /></label>
      <label>По<input type="date" required value={last} min={start} onChange={e => setLast(e.target.value)} /></label>
    </div>
    <button className="primary" disabled={!start || !last || start > last || start > today}>Применить даты</button>
  </form>
}

export function Filters({ query, details = false }: { query: Query; details?: boolean }) {
  const { catalog, updateQuery, saveSettings } = useWorkspace()
  const [saving, setSaving] = useState(false)
  const arrows = canShift(query.preset)
  return <div className="filters toolbar">
    {!details && <>
      <Choices label="Все устройства" options={catalog.devices} values={query.devices}
        onChange={devices => updateQuery({ devices })} />
      <select aria-label="Категория" value={query.category || ''} onChange={e => updateQuery({ category: e.target.value || null })}>
        <option value="">Все категории</option>
        {catalog.categories.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
      </select>
      {!!catalog.tags.length && <Choices label="Все теги" values={query.tags}
        options={catalog.tags.map(id => ({ id, name: id }))} onChange={tags => updateQuery({ tags })} />}
    </>}
    <div className="period">
      {arrows && <button aria-label="Предыдущий период" onClick={() => updateQuery(shift(query, -1))}>‹</button>}
      <Popup label="Период" title={rangeLabel(query)}>{close =>
        <Calendar query={query} apply={next => { updateQuery(next); close() }} />}
      </Popup>
      {arrows && <button aria-label="Следующий период" disabled={query.endMs > Date.now()}
        onClick={() => updateQuery(shift(query, 1))}>›</button>}
    </div>
    <label className="game-mode">Игры
      <select aria-label="Время в играх" value={query.gameMode} disabled={saving} onChange={async e => {
        setSaving(true)
        try { await saveSettings({ gameMode: e.target.value as Query['gameMode'] }) }
        finally { setSaving(false) }
      }}>
        <option value="screen">На экране</option>
        <option value="runtime">Общее время запуска</option>
      </select>
    </label>
  </div>
}
