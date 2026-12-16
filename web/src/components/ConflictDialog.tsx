import { useState } from 'react'
import { timestamp } from '../format'
import { useAction, useWorkspace } from '../workspace'

export type Conflict = {
  id: string; entity: string; field: string
  variants: { value: unknown; created?: number; origin?: string }[]
}
const names: Record<string,string> = {
  label: 'Название', category: 'Категория', definition: 'Свойства категории',
  merge: 'Объединение', split: 'Разделение', gapMinutes: 'Перерыв между сессиями',
}

export function ConflictDialog({ conflict }: { conflict: Conflict }) {
  const { catalog } = useWorkspace()
  const { run, busy, error } = useAction()
  const [later, defer] = useState(false)
  const { id, entity, field, variants } = conflict
  const label = catalog.apps.find(app => app.id === entity)?.label || catalog.categories.find(c => c.id === entity)?.name
  if (later) return <button onClick={() => defer(false)}>Вернуться к конфликту · {label || names[field]}</button>
  return <section className="panel stack" aria-label="Конфликт изменений">
    <h2>{names[field] || field}{label && ' · ' + label}</h2>
    <p>На устройствах сохранились разные значения. Какое оставить?</p>
    {variants.map(({ value, created, origin }, i) => <div key={i} className="panel-head">
      <div>
        <strong>{value == null ? 'Удалить' : field === 'category' ? catalog.categories.find(c => c.id === value)?.name || String(value)
          : typeof value === 'object' ? JSON.stringify(value) : String(value)}</strong>
        <div className="muted">{catalog.devices.find(d => d.id === origin)?.name || origin} {created && timestamp(created)}</div>
      </div>
      <button disabled={busy} onClick={() => run('resolve', { id, value })}>Выбрать вариант {i+1}</button>
    </div>)}
    {error && <span role="alert">{error}</span>}
    <div><button disabled={busy} onClick={() => defer(true)}>Решить позже</button></div>
  </section>
}
